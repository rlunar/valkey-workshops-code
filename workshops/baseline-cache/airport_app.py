import streamlit as st
import time
import json
import pandas as pd
import plotly.express as px
import os
from dotenv import load_dotenv
from sqlalchemy import text
from core import get_cache_client, get_db_engine

# Load environment variables
load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"))

# --- CONNECTIVITY ---
@st.cache_resource
def get_db_connection():
    """Get the PostgreSQL airline database engine"""
    return get_db_engine()

def get_cache_connection():
    """Get Valkey/Redis cache connection"""
    return get_cache_client()


def get_flight_sql_query():
    """One flight with its route, airports and airplane.

    routes keeps one row per validity period, so the join picks the version of
    the route that was in force at the flight's scheduled departure.
    """
    return """
        SELECT
            f.flight_id,
            f.route_no AS flightno,
            r.departure_airport AS from_airport,
            r.arrival_airport AS to_airport,
            f.scheduled_departure AS departure,
            f.scheduled_arrival AS arrival,
            f.status,
            ap.model AS airplane,
            dep.city AS from_city,
            arr.city AS to_city
        FROM flights f
        JOIN routes r ON r.route_no = f.route_no
                     AND r.validity @> f.scheduled_departure
        JOIN airplanes ap ON ap.airplane_code = r.airplane_code
        JOIN airports dep ON dep.airport_code = r.departure_airport
        JOIN airports arr ON arr.airport_code = r.arrival_airport
        WHERE f.flight_id = :flight_id
    """.strip()


def get_manifest_sql_query():
    """Every passenger on one flight, with the seat from the boarding pass."""
    return """
        SELECT
            bp.seat_no AS seat,
            t.passenger_name,
            t.passenger_id,
            s.fare_conditions,
            s.price
        FROM segments s
        JOIN tickets t ON t.ticket_no = s.ticket_no
        LEFT JOIN boarding_passes bp ON bp.ticket_no = s.ticket_no
                                    AND bp.flight_id = s.flight_id
        WHERE s.flight_id = :flight_id
        ORDER BY bp.seat_no
    """.strip()


def get_passenger_flights_sql_query():
    """A passenger's last 10 flights.

    tickets has no index on passenger_id, so PostgreSQL scans all 21 million
    tickets to find this passenger: the slow query the cache is for.
    MATERIALIZED keeps that scan first, then the joins use primary keys.
    """
    return """
        WITH trips AS MATERIALIZED (
            SELECT ticket_no, book_ref, passenger_name
            FROM tickets
            WHERE passenger_id = :passenger_id
        )
        SELECT
            trips.book_ref,
            trips.passenger_name,
            bp.seat_no AS seat,
            s.fare_conditions,
            s.price,
            f.route_no AS flightno,
            f.scheduled_departure AS departure,
            f.scheduled_arrival AS arrival,
            dep.airport_name AS departure_airport,
            r.departure_airport AS departure_iata,
            arr.airport_name AS arrival_airport,
            r.arrival_airport AS arrival_iata,
            ap.model AS airplane
        FROM trips
        JOIN segments s ON s.ticket_no = trips.ticket_no
        JOIN flights f ON f.flight_id = s.flight_id
        JOIN routes r ON r.route_no = f.route_no
                     AND r.validity @> f.scheduled_departure
        JOIN airports dep ON dep.airport_code = r.departure_airport
        JOIN airports arr ON arr.airport_code = r.arrival_airport
        JOIN airplanes ap ON ap.airplane_code = r.airplane_code
        LEFT JOIN boarding_passes bp ON bp.ticket_no = s.ticket_no
                                    AND bp.flight_id = s.flight_id
        ORDER BY f.scheduled_departure DESC
        LIMIT 10
    """.strip()


# --- DATA LOGIC: FLIGHT DETAILS ---
def fetch_flight_db(flight_id, sql_query=None):
    """Fetch flight details from database"""
    start = time.time()

    engine = get_db_connection()
    query = text(sql_query or get_flight_sql_query())

    with engine.connect() as conn:
        result = conn.execute(query, {"flight_id": flight_id})
        row = result.fetchone()
        if row:
            data = dict(row._mapping)
            # Rename for backward compatibility
            data['from'] = data.pop('from_airport')
            data['to'] = data.pop('to_airport')
        else:
            data = None
    
    return data, (time.time() - start) * 1000

# --- DATA LOGIC: MANIFEST (HEAVY QUERY) ---
def fetch_manifest_db(flight_id, sql_query=None):
    """Fetch flight manifest with passenger details (heavy JOIN operation)"""
    start = time.time()

    engine = get_db_connection()
    query = text(sql_query or get_manifest_sql_query())

    with engine.connect() as conn:
        result = conn.execute(query, {"flight_id": flight_id})
        data = [dict(row._mapping) for row in result]

    return data, (time.time() - start) * 1000

# --- DATA LOGIC: PASSENGER FLIGHTS (COMPLEX QUERY) ---
def fetch_passenger_flights_db(passenger_id, sql_query=None):
    """Fetch all flights for a passenger (complex multi-table JOIN)"""
    start = time.time()

    engine = get_db_connection()
    query = text(sql_query or get_passenger_flights_sql_query())

    with engine.connect() as conn:
        result = conn.execute(query, {"passenger_id": passenger_id})
        data = [dict(row._mapping) for row in result]
    
    return data, (time.time() - start) * 1000

# --- DATA LOGIC: PASSENGERS TO PICK FROM ---
@st.cache_data(ttl=3600)
def get_flight_passengers(flight_id):
    """Ten passengers of the chosen flight, read through the flight_id index."""
    engine = get_db_connection()
    query = text("""
        SELECT t.passenger_id, t.passenger_name
        FROM segments s
        JOIN tickets t ON t.ticket_no = s.ticket_no
        WHERE s.flight_id = :flight_id
        ORDER BY t.ticket_no
        LIMIT 10
    """)
    with engine.connect() as conn:
        result = conn.execute(query, {"flight_id": int(flight_id)})
        return [dict(row._mapping) for row in result]

# --- CACHE ASIDE WRAPPERS ---
def get_data_cache_aside(
    key_prefix,
    identifier,
    fetch_func,
    cache,
    sql_query,
    query_parameters,
):
    key = f"{key_prefix}:{identifier}"

    # 1. Try Cache
    start = time.time()
    cached = cache.get(key)
    if cached:
        request_details = {
            "cache_key": key,
            "cache_operation": "GET hit",
            "sql_query": sql_query,
            "query_parameters": query_parameters,
            "sql_executed": False,
        }
        return (
            json.loads(cached),
            (time.time() - start) * 1000,
            "HIT",
            request_details,
        )

    # 2. DB Fallback
    data, db_time = fetch_func(identifier, sql_query)

    # 3. Populate Cache (if data exists)
    if data:
        cache.set(key, json.dumps(data, default=str), ttl=3600)

    request_details = {
        "cache_key": key,
        "cache_operation": "GET miss → SET" if data else "GET miss",
        "sql_query": sql_query,
        "query_parameters": query_parameters,
        "sql_executed": True,
    }
    return data, db_time, "MISS", request_details

# --- STREAMLIT UI ---
st.set_page_config(
    page_title="Valkey Cache Demo",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# Add Valkey logo and title
col_logo, col_title = st.columns([1, 4])
with col_logo:
    st.image("https://valkey.io/img/valkey-horizontal.svg", width=200)
with col_title:
    st.title("Airline database: PostgreSQL queries vs. Valkey cache")
    st.caption("Demonstrating cache-aside pattern with complex SQL queries")

# Initialize session state
if 'history' not in st.session_state:
    st.session_state.history = []

# Initialize cache connection
if 'cache' not in st.session_state:
    st.session_state.cache = get_cache_connection()

# Main layout
col_input, col_stats = st.columns([1, 2])

with col_input:
    st.subheader("Query Controls")
    
    # Flight ID input
    flight_id = st.number_input("Flight ID", value=115, step=1, min_value=1)
    
    st.markdown("---")
    
    # Passenger selection
    st.subheader("Passenger Selection")
    passengers = get_flight_passengers(flight_id)
    
    if passengers:
        # Show the name and travel document; the document number is the passenger_id
        passenger_options = {
            f"{p['passenger_name']} ({p['passenger_id']})": p['passenger_id']
            for p in passengers
        }
        
        selected_display = st.selectbox(
            "Select Passenger",
            options=list(passenger_options.keys()),
            help="Passengers of the flight above; choose one to view their flights"
        )
        
        selected_passenger = passenger_options[selected_display]
    else:
        st.warning("No passengers found on this flight")
        selected_passenger = None
    
    st.markdown("---")
    
    # ACTION BUTTONS
    if st.button("🔍 Get Flight Details (Simple Query)", width='stretch'):
        try:
            sql_query = get_flight_sql_query()
            res, lat, stat, request_details = get_data_cache_aside(
                "flight",
                flight_id,
                fetch_flight_db,
                st.session_state.cache,
                sql_query,
                {"flight_id": flight_id},
            )

            source = "Valkey Cache" if stat == "HIT" else "Database"
            st.session_state.history.append({
                "Type": "Flight Details",
                "Latency": lat,
                "Source": source,
                "Cache Status": stat,
                "Cache Key": request_details["cache_key"],
                "Cache Operation": request_details["cache_operation"],
                "SQL Query": request_details["sql_query"],
                "Query Parameters": request_details["query_parameters"],
                "SQL Executed": request_details["sql_executed"],
            })

            if res:
                st.success(f"✅ Flight {res['from']} → {res['to']}")
                st.json({
                    "Flight ID": res['flight_id'],
                    "Flight": res['flightno'],
                    "Route": f"{res['from']} ({res['from_city']}) → {res['to']} ({res['to_city']})",
                    "Airplane": res['airplane'],
                    "Departure": str(res.get('departure', 'N/A')),
                    "Arrival": str(res.get('arrival', 'N/A')),
                    "Status": res['status']
                })
            else:
                st.error("❌ Flight not found")
        except Exception as e:
            st.error(f"Error: {e}")

    if st.button("📋 Get Manifest (3-Table JOIN)", width='stretch'):
        try:
            sql_query = get_manifest_sql_query()
            res, lat, stat, request_details = get_data_cache_aside(
                "manifest",
                flight_id,
                fetch_manifest_db,
                st.session_state.cache,
                sql_query,
                {"flight_id": flight_id},
            )

            source = "Valkey Cache" if stat == "HIT" else "Database (2 JOINs, 3 table references)"
            st.session_state.history.append({
                "Type": "Flight Manifest",
                "Latency": lat,
                "Source": source,
                "Cache Status": stat,
                "Cache Key": request_details["cache_key"],
                "Cache Operation": request_details["cache_operation"],
                "SQL Query": request_details["sql_query"],
                "Query Parameters": request_details["query_parameters"],
                "SQL Executed": request_details["sql_executed"],
            })

            if res:
                st.success(f"✅ Manifest loaded: {len(res)} passengers")
                
                # Format passenger data for display
                df = pd.DataFrame(res)
                st.dataframe(df, width='stretch', hide_index=True)
            else:
                st.warning("⚠ No passengers found for this flight")
        except Exception as e:
            st.error(f"Error: {e}")

    if st.button("✈️ Get Passenger Flights (8-Table JOIN)", width='stretch'):
        if not selected_passenger:
            st.error("❌ No passenger selected")
        else:
            try:
                sql_query = get_passenger_flights_sql_query()
                res, lat, stat, request_details = get_data_cache_aside(
                    "passenger_flights",
                    selected_passenger,
                    fetch_passenger_flights_db,
                    st.session_state.cache,
                    sql_query,
                    {"passenger_id": selected_passenger},
                )

                source = "Valkey Cache" if stat == "HIT" else "Database (7 JOINs, 8 table references)"
                st.session_state.history.append({
                    "Type": "Passenger Flights",
                    "Latency": lat,
                    "Source": source,
                    "Cache Status": stat,
                    "Cache Key": request_details["cache_key"],
                    "Cache Operation": request_details["cache_operation"],
                    "SQL Query": request_details["sql_query"],
                    "Query Parameters": request_details["query_parameters"],
                    "SQL Executed": request_details["sql_executed"],
                })

                if res:
                    passenger_name = res[0]['passenger_name']
                    st.success(f"✅ Found {len(res)} flights for {passenger_name}")
                    
                    # Cache hits come back as JSON strings; normalize the types
                    df = pd.DataFrame(res)
                    for column in ['flightno', 'departure_iata', 'arrival_iata', 'departure',
                                   'arrival', 'airplane', 'seat', 'fare_conditions', 'book_ref']:
                        df[column] = df[column].astype(str)
                    df['price'] = pd.to_numeric(df['price'], errors='coerce')
                    
                    display_df = pd.DataFrame({
                        'Booking': df['book_ref'],
                        'Flight': df['flightno'],
                        'Route': df['departure_iata'] + ' → ' + df['arrival_iata'],
                        'Departure': df['departure'],
                        'Arrival': df['arrival'],
                        'Airplane': df['airplane'],
                        'Class': df['fare_conditions'],
                        'Seat': df['seat'].replace('None', '—'),
                        'Price': df['price'].round(2).astype(str)
                    })
                    
                    st.dataframe(display_df, width='stretch', hide_index=True)
                    
                    with st.expander("📊 View Detailed Flight Information"):
                        st.json({
                            "Passenger": passenger_name,
                            "Passenger ID": selected_passenger,
                            "Flights shown": len(res),
                            "Total spent": f"{sum(df['price']):.2f}",
                            "Airports visited": len(set(df['departure_iata'].tolist() + df['arrival_iata'].tolist()))
                        })
                else:
                    st.warning(f"⚠ No flights found for passenger {selected_passenger}")
            except Exception as e:
                st.error(f"Error: {e}")

    st.markdown("---")
    
    if st.button("🗑️ Flush Cache", width='stretch'):
        try:
            st.session_state.cache.flush_all()
            st.session_state.history = []
            st.warning("🧹 Cache flushed successfully")
        except Exception as e:
            st.error(f"Error flushing cache: {e}")

# Visualization and Statistics
with col_stats:
    st.subheader("Performance Metrics")
    
    if st.session_state.history:
        df = pd.DataFrame(st.session_state.history)
        
        # Latest query metrics
        last = st.session_state.history[-1]
        c1, c2, c3 = st.columns(3)
        c1.metric("Last Query", last['Type'])
        c2.metric("Latency", f"{last['Latency']:.3f} ms")
        c3.metric("Source", last['Source'])

        st.markdown("### Request Details")
        request_indexes = [
            index
            for index in range(len(st.session_state.history) - 1, -1, -1)
            if "Cache Key" in st.session_state.history[index]
        ]
        if request_indexes:
            selected_request_index = st.selectbox(
                "Inspect request",
                options=request_indexes,
                format_func=lambda index: (
                    f"#{index + 1} · "
                    f"{st.session_state.history[index]['Type']} · "
                    f"{st.session_state.history[index]['Cache Status']}"
                ),
                key="request_details_index",
            )
            selected_request = st.session_state.history[selected_request_index]

            detail_col, execution_col = st.columns([3, 1])
            with detail_col:
                st.markdown("**Valkey cache key**")
                st.code(selected_request["Cache Key"], language="text")
            with execution_col:
                st.metric("Cache operation", selected_request["Cache Operation"])
                st.metric(
                    "SQL execution",
                    "Executed" if selected_request["SQL Executed"] else "Skipped",
                )

            st.markdown("**SQL query**")
            st.code(selected_request["SQL Query"], language="sql")
            st.markdown("**Bound parameters**")
            st.json(selected_request["Query Parameters"])

            if not selected_request["SQL Executed"]:
                st.info(
                    "Valkey returned a cache hit, so this SQL query was not sent "
                    "to the database."
                )
        else:
            st.info(
                "Run a query to capture its SQL text, bound parameters, and "
                "Valkey cache key."
            )

        st.markdown("---")
        
        # Latency comparison chart
        fig = px.bar(
            df, 
            x=df.index, 
            y="Latency", 
            color="Source",
            title="Query Latency Comparison (Lower is Better)",
            labels={"index": "Query Number", "Latency": "Latency (ms)"},
            color_discrete_map={
                "Database": "#FF4B4B",
                "Database (2 JOINs, 3 table references)": "#CC3333",
                "Database (7 JOINs, 8 table references)": "#8B0000",
                "Valkey Cache": "#00C805"
            },
            text_auto='.0f'
        )
        fig.update_layout(
            xaxis_title="Query Number",
            yaxis_title="Latency (ms)",
            showlegend=True,
            height=400
        )
        st.plotly_chart(fig, width='stretch')
        
        # Summary statistics
        st.markdown("### Summary Statistics")
        
        cache_hits = df[df['Source'].str.contains('Cache', case=False)]
        db_queries = df[~df['Source'].str.contains('Cache', case=False)]
        
        col_a, col_b = st.columns(2)
        
        with col_a:
            st.metric(
                "Total Queries",
                len(df),
                help="Total number of queries executed"
            )
            if len(cache_hits) > 0:
                st.metric(
                    "Cache Hits",
                    len(cache_hits),
                    f"{len(cache_hits)/len(df)*100:.2f}%"
                )
                st.metric(
                    "Avg Cache Latency",
                    f"{cache_hits['Latency'].mean():.3f} ms"
                )
        
        with col_b:
            if len(db_queries) > 0:
                st.metric(
                    "Database Queries",
                    len(db_queries),
                    f"{len(db_queries)/len(df)*100:.2f}%"
                )
                st.metric(
                    "Avg DB Latency",
                    f"{db_queries['Latency'].mean():.3f} ms"
                )
                
                if len(cache_hits) > 0:
                    speedup = db_queries['Latency'].mean() / cache_hits['Latency'].mean()
                    st.metric(
                        "Cache Speedup",
                        f"{speedup:.2f}x faster",
                        help="How much faster cache is compared to database"
                    )
    else:
        st.info("👆 Execute queries above to see performance metrics")
        
        st.markdown("""
        ### How it works:
        
        1. **Flush Cache** - Clears all cached data
        2. **First Query** - Data fetched from database (slower)
        3. **Cached** - Data stored in Valkey with TTL
        4. **Subsequent Queries** - Data served from cache (faster)
        
        ### Query Complexity:
        - **Flight Details**: 4 JOINs, 5 table references; returns one row by primary key
        - **Flight Manifest**: 2 JOINs, 3 table references; returns many passengers
        - **Passenger Flights**: 7 JOINs, 8 table references; scans 21 million tickets, returns up to 10 rows
        
        ### Try it:
        - Click "Get Flight Details" twice to see cache speedup
        - Click "Get Manifest" to see 3-table JOIN performance
        - Click "Get Passenger Flights" to see 8-table JOIN performance
        - Compare database vs cache latency in the chart
        - Notice how complex queries benefit most from caching!
        """)
