"""
Cache-Aside Pattern Demo

Demonstrates the cache-aside pattern on the PostgreSQL airline database
(Postgres Pro demo, airtravel_2y):
- simple lookups by key (queries 1-2)
- joins with aggregations (queries 3-4)
- joins over millions of rows (queries 5-7)

Shows performance improvements from caching simple to complex queries.
"""

import sys
import os
from pathlib import Path
from dotenv import load_dotenv
import typer
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich import box
from rich.prompt import Confirm
from tqdm import tqdm
import time

# Load environment variables
load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"))

# Add parent directory to path to import cache_aside
sys.path.insert(0, str(Path(__file__).parent.parent))

from daos.cache_aside import CacheAside

# Initialize typer app and rich console
app = typer.Typer(help="Cache-Aside Pattern Demonstration")
console = Console()

# Global verbose flag
VERBOSE = False


def print_section(title: str):
    """Print a formatted section header using rich."""
    console.print()
    console.print(Panel(f"[bold cyan]{title}[/bold cyan]", box=box.DOUBLE))


def get_cache_key(query: str) -> str:
    """Generate cache key from query (same logic as CacheAside)."""
    import hashlib
    query_hash = hashlib.sha256(query.encode()).hexdigest()
    return f"query:{query_hash}"


def print_query_info(query: str, cache_key: str = None):
    """Print query and cache key information in verbose mode."""
    if VERBOSE:
        console.print("\n[dim]─── Query Details ───[/dim]")
        console.print(Panel(
            f"[cyan]{query.strip()}[/cyan]",
            title="[bold]SQL Query[/bold]",
            border_style="dim",
            box=box.ROUNDED
        ))
        if cache_key:
            console.print(f"[dim]Cache Key:[/dim] [yellow]{cache_key}[/yellow]")
            console.print(f"[dim]Key Hash:[/dim] [yellow]{cache_key.split(':')[1][:16]}...[/yellow]")


def print_query_result(query_name: str, results: list, source: str, latency: float, show_data: bool = True, show_query: bool = False, query: str = None, cache_key: str = None):
    """Print query execution results in a formatted way using rich."""
    # Show query details if verbose and show_query is True
    if VERBOSE and show_query and query:
        print_query_info(query, cache_key)
    
    # Color code based on source
    source_color = "green" if source == "CACHE_HIT" else "yellow"
    icon = "✓" if source == "CACHE_HIT" else "⚡"
    
    console.print(f"\n{icon} [bold]{query_name}[/bold]")
    console.print(f"   Source: [{source_color}]{source:12}[/{source_color}] | Latency: [magenta]{latency:7.2f} ms[/magenta]")
    
    if show_data and results:
        console.print(f"   Results: [cyan]{len(results)} row(s)[/cyan]")
        if len(results) <= 5 and len(results) > 0:
            # Show all results for small datasets
            console.print(f"   Data: {results[0] if len(results) == 1 else results[:2]}")
        elif len(results) > 0:
            # Show first result for large datasets
            console.print(f"   Sample: {results[0]}")


def demo_simple_queries(cache: CacheAside):
    """Demo simple queries: lookups by primary key"""
    print_section("SIMPLE QUERIES - Lookups by Key")
    
    # Query 12: Get passenger with details by passenger ID
    query_12 = """
        SELECT
            b.book_ref,
            b.book_date,
            b.total_amount,
            t.ticket_no,
            t.passenger_name,
            t.outbound
        FROM bookings b
        JOIN tickets t ON t.book_ref = b.book_ref
        WHERE b.book_ref = 'WBK39Y'
        ORDER BY t.ticket_no
    """
    
    cache_key_12 = get_cache_key(query_12)
    
    console.print("\n🔍 [bold]Query 1: A booking and its tickets by reference[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_12, cache_key_12)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_12, ttl=3600)
    print_query_result("   Execution 1", results, source, latency, show_query=False)
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_12)
    print_query_result("   Execution 2", results, source, latency, show_query=False)
    
    # Query 2: An airport by its code code
    query_14 = """
        SELECT
            airport_code,
            airport_name,
            city,
            country,
            coordinates,
            timezone
        FROM airports
        WHERE airport_code = 'JFK'
    """
    
    cache_key_14 = get_cache_key(query_14)
    
    console.print("\n\n🔍 [bold]Query 2: An airport by its code[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_14, cache_key_14)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_14, ttl=7200)
    print_query_result("   Execution 1", results, source, latency, show_query=False)
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_14)
    print_query_result("   Execution 2", results, source, latency, show_query=False)


def demo_medium_queries(cache: CacheAside):
    """Demo medium queries: joins with aggregations"""
    print_section("MEDIUM QUERIES - Multi-Table Joins with Aggregations")
    
    # Query 6b: Find all distinct flights departing from JFK
    query_6b = """
        SELECT
            r.arrival_airport,
            a.airport_name,
            a.city,
            a.country,
            COUNT(*) AS flights
        FROM flights f
        JOIN routes r ON r.route_no = f.route_no
                     AND r.validity @> f.scheduled_departure
        JOIN airports a ON a.airport_code = r.arrival_airport
        WHERE r.departure_airport = 'JFK'
        GROUP BY r.arrival_airport, a.airport_name, a.city, a.country
        ORDER BY flights DESC, r.arrival_airport
    """
    
    cache_key_6b = get_cache_key(query_6b)
    
    console.print("\n🔍 [bold]Query 3: Destinations from JFK by number of flights[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_6b, cache_key_6b)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_6b, ttl=1800)
    print_query_result("   Execution 1", results, source, latency, show_data=False, show_query=False)
    if results:
        console.print(f"   Top 3 destinations: {results[:3]}")
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_6b)
    print_query_result("   Execution 2", results, source, latency, show_data=False, show_query=False)
    
    # Query 10: Find passengers by city and country
    query_10 = """
        SELECT
            s.fare_conditions,
            COUNT(*) AS tickets,
            ROUND(AVG(s.price), 2) AS avg_price
        FROM segments s
        JOIN flights f ON f.flight_id = s.flight_id
        WHERE f.route_no = 'PG0231'
        GROUP BY s.fare_conditions
        ORDER BY avg_price DESC
    """
    
    cache_key_10 = get_cache_key(query_10)
    
    console.print("\n\n🔍 [bold]Query 4: Fare classes on route PG0231[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_10, cache_key_10)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_10, ttl=1800)
    print_query_result("   Execution 1", results, source, latency, show_data=False, show_query=False)
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_10)
    print_query_result("   Execution 2", results, source, latency, show_data=False, show_query=False)


def demo_advanced_queries(cache: CacheAside):
    """Demo advanced queries: joins over millions of rows"""
    print_section("ADVANCED QUERIES - Complex Multi-Table Joins")
    
    # Query 3: Upcoming flights for a passenger with full details
    query_3 = """
        WITH trips AS MATERIALIZED (
            SELECT ticket_no, passenger_name
            FROM tickets
            WHERE passenger_id = 'CN 3954659102685'
        )
        SELECT
            trips.passenger_name,
            s.fare_conditions,
            s.price,
            f.route_no,
            f.scheduled_departure,
            f.scheduled_arrival,
            dep.airport_name AS departure_airport,
            arr.airport_name AS arrival_airport,
            ap.model AS airplane
        FROM trips
        JOIN segments s ON s.ticket_no = trips.ticket_no
        JOIN flights f ON f.flight_id = s.flight_id
        JOIN routes r ON r.route_no = f.route_no
                     AND r.validity @> f.scheduled_departure
        JOIN airports dep ON dep.airport_code = r.departure_airport
        JOIN airports arr ON arr.airport_code = r.arrival_airport
        JOIN airplanes ap ON ap.airplane_code = r.airplane_code
        WHERE f.scheduled_departure > bookings.now()
        ORDER BY f.scheduled_departure
    """
    
    cache_key_3 = get_cache_key(query_3)
    
    console.print("\n🔍 [bold]Query 5: Upcoming flights of a passenger who has none[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_3, cache_key_3)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_3, ttl=300)
    print_query_result("   Execution 1", results, source, latency, show_data=False, show_query=False)
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_3)
    print_query_result("   Execution 2", results, source, latency, show_data=False, show_query=False)
    
    # Query 4: Flight manifest - all passengers on a specific flight
    query_4 = """
        SELECT
            bp.seat_no,
            t.passenger_name,
            t.passenger_id,
            s.fare_conditions,
            s.price
        FROM segments s
        JOIN tickets t ON t.ticket_no = s.ticket_no
        LEFT JOIN boarding_passes bp ON bp.ticket_no = s.ticket_no
                                    AND bp.flight_id = s.flight_id
        WHERE s.flight_id = 115
        ORDER BY bp.seat_no
    """
    
    cache_key_4 = get_cache_key(query_4)
    
    console.print("\n\n🔍 [bold]Query 6: Passenger manifest of flight 115[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_4, cache_key_4)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_4, ttl=600)
    print_query_result("   Execution 1", results, source, latency, show_data=False, show_query=False)
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_4)
    print_query_result("   Execution 2", results, source, latency, show_data=False, show_query=False)
    
    # Query 10: Recent bookings with passenger details and geographic information
    query_10 = """
        SELECT
            f.route_no,
            f.scheduled_departure,
            dep.city AS departure_city,
            arr.city AS arrival_city,
            t.passenger_name,
            s.fare_conditions,
            s.price
        FROM flights f
        JOIN routes r ON r.route_no = f.route_no
                     AND r.validity @> f.scheduled_departure
        JOIN airports dep ON dep.airport_code = r.departure_airport
        JOIN airports arr ON arr.airport_code = r.arrival_airport
        JOIN segments s ON s.flight_id = f.flight_id
        JOIN tickets t ON t.ticket_no = s.ticket_no
        WHERE f.scheduled_departure >= date_trunc('day', bookings.now())
          AND f.scheduled_departure < date_trunc('day', bookings.now()) + INTERVAL '1 day'
        ORDER BY f.scheduled_departure, t.ticket_no
        LIMIT 10
    """
    
    cache_key_10 = get_cache_key(query_10)
    
    console.print("\n\n🔍 [bold]Query 7: Passengers departing on the current day[/bold]")
    
    # Show query once in verbose mode
    if VERBOSE:
        print_query_info(query_10, cache_key_10)
    
    console.print("\n   First execution (CACHE_MISS ❌ expected):")
    results, source, latency = cache.execute_query(query_10, ttl=300)
    print_query_result("   Execution 1", results, source, latency, show_data=False, show_query=False)
    
    console.print("\n   Second execution (CACHE_HIT ✅ expected):")
    results, source, latency = cache.execute_query(query_10)
    print_query_result("   Execution 2", results, source, latency, show_data=False, show_query=False)


def demo_cache_invalidation(cache: CacheAside):
    """Demo cache invalidation functionality"""
    print_section("CACHE INVALIDATION DEMO")
    
    query = """
        SELECT
            airport_code,
            airport_name,
            city,
            country,
            timezone
        FROM airports
        WHERE airport_code = 'LAX'
    """
    
    print("\n🔍 Testing cache invalidation")
    
    # First execution
    print("\n   1. First execution (CACHE_MISS) ❌:")
    results, source, latency = cache.execute_query(query)
    print_query_result("      ", results, source, latency)
    
    # Second execution (cached)
    print("\n   2. Second execution (CACHE_HIT) ✅:")
    results, source, latency = cache.execute_query(query)
    print_query_result("      ", results, source, latency)
    
    # Invalidate cache
    print("\n   3. Invalidating cache...")
    invalidated = cache.invalidate_query(query)
    print(f"      Cache invalidated: {invalidated}")
    
    # Third execution (cache miss after invalidation)
    print("\n   4. After invalidation (CACHE_MISS) ❌:")
    results, source, latency = cache.execute_query(query)
    print_query_result("      ", results, source, latency)


def demo_performance_comparison(cache: CacheAside):
    """Show performance comparison table using fresh queries"""
    print_section("PERFORMANCE COMPARISON SUMMARY")
    
    print("\n📊 Running fresh queries to measure true performance impact...")
    print("   (Using queries similar to those demonstrated above)\n")
    
    # Use queries with similar complexity to the demo queries
    queries = {
        "Simple (1 table, by key)": """
            SELECT airport_code, airport_name, city, country, timezone
            FROM airports
            WHERE airport_code = 'FRA'
        """,
        "Medium (3 tables + GROUP BY)": """
            SELECT r.arrival_airport, a.airport_name, COUNT(*) AS flights
            FROM flights f
            JOIN routes r ON r.route_no = f.route_no
                         AND r.validity @> f.scheduled_departure
            JOIN airports a ON a.airport_code = r.arrival_airport
            WHERE r.departure_airport = 'LAX'
            GROUP BY r.arrival_airport, a.airport_name
            ORDER BY flights DESC
        """,
        "Advanced (7 tables, 21M tickets)": """
            WITH trips AS MATERIALIZED (
                SELECT ticket_no, passenger_name
                FROM tickets
                WHERE passenger_id = 'FR 9343301304889'
            )
            SELECT trips.passenger_name, s.fare_conditions, s.price,
                   f.route_no, f.scheduled_departure,
                   dep.airport_name AS departure_airport,
                   arr.airport_name AS arrival_airport,
                   ap.model AS airplane
            FROM trips
            JOIN segments s ON s.ticket_no = trips.ticket_no
            JOIN flights f ON f.flight_id = s.flight_id
            JOIN routes r ON r.route_no = f.route_no
                         AND r.validity @> f.scheduled_departure
            JOIN airports dep ON dep.airport_code = r.departure_airport
            JOIN airports arr ON arr.airport_code = r.arrival_airport
            JOIN airplanes ap ON ap.airplane_code = r.airplane_code
            ORDER BY f.scheduled_departure
        """
    }
    
    comparison_data = []
    
    for query_type, query in queries.items():
        # First, ensure cache is clear for this query
        cache.invalidate_query(query)
        
        # Get DB time (cache miss)
        _, _, db_latency = cache.execute_query(query)
        
        # Get cached time (cache hit)
        _, _, cache_latency = cache.execute_query(query)
        
        improvement = db_latency / cache_latency if cache_latency > 0 else 0
        
        comparison_data.append([
            query_type,
            f"{db_latency:.3f} ms",
            f"{cache_latency:.3f} ms",
            f"{improvement:.2f}x faster"
        ])
    
    # Create rich table
    table = Table(title="📊 Performance Comparison", box=box.ROUNDED, show_lines=True)
    table.add_column("Query Type", style="cyan", no_wrap=True)
    table.add_column("Database", style="yellow", justify="right")
    table.add_column("Cache", style="green", justify="right")
    table.add_column("Improvement", style="magenta bold", justify="right")
    
    for row in comparison_data:
        table.add_row(*row)
    
    console.print(table)


def demo_summary_statistics(stats: list):
    """Show summary statistics from all demo queries"""
    print_section("DEMO QUERIES PERFORMANCE SUMMARY")
    
    console.print("\n📈 Performance metrics from all executed queries:\n")
    
    # Calculate statistics
    cache_misses = [s for s in stats if s['source'] == 'CACHE_MISS']
    cache_hits = [s for s in stats if s['source'] == 'CACHE_HIT']
    
    if cache_misses and cache_hits:
        # DB (Cache Miss) statistics
        min_miss_latency = min(s['latency'] for s in cache_misses)
        avg_miss_latency = sum(s['latency'] for s in cache_misses) / len(cache_misses)
        max_miss_latency = max(s['latency'] for s in cache_misses)
        
        # Cache (Cache Hit) statistics
        min_hit_latency = min(s['latency'] for s in cache_hits)
        avg_hit_latency = sum(s['latency'] for s in cache_hits) / len(cache_hits)
        max_hit_latency = max(s['latency'] for s in cache_hits)
        
        # Create two-column table for DB vs Cache comparison
        table = Table(title="📈 Performance Metrics", box=box.ROUNDED, show_lines=True)
        table.add_column("Metric", style="cyan bold", no_wrap=True)
        table.add_column("Database (Cache Miss)", style="yellow", justify="right")
        table.add_column("Cache (Cache Hit)", style="green", justify="right")
        table.add_column("Speedup", style="magenta bold", justify="right")
        
        # Query counts
        table.add_row(
            "Total Queries",
            str(len(cache_misses)),
            str(len(cache_hits)),
            ""
        )
        
        # Add separator
        table.add_row("", "", "", "")
        
        # Min latency
        table.add_row(
            "Min Latency",
            f"{min_miss_latency:.3f} ms",
            f"{min_hit_latency:.3f} ms",
            f"{min_miss_latency / min_hit_latency:.2f}x"
        )
        
        # Avg latency
        table.add_row(
            "Avg Latency",
            f"{avg_miss_latency:.3f} ms",
            f"{avg_hit_latency:.3f} ms",
            f"{avg_miss_latency / avg_hit_latency:.2f}x"
        )
        
        # Max latency
        table.add_row(
            "Max Latency",
            f"{max_miss_latency:.3f} ms",
            f"{max_hit_latency:.3f} ms",
            f"{max_miss_latency / max_hit_latency:.2f}x"
        )
        
        # Add separator
        table.add_row("", "", "", "")
        
        # Best case speedup
        table.add_row(
            "Best Case",
            f"{max_miss_latency:.3f} ms",
            f"{min_hit_latency:.3f} ms",
            f"[bold]{max_miss_latency / min_hit_latency:.2f}x faster[/bold]"
        )
        
        console.print(table)


@app.command()
def run(
    interactive: bool = typer.Option(
        False,
        "--interactive",
        "-i",
        help="Run demo step-by-step with prompts"
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show SQL queries and cache keys"
    ),
    flush: bool = typer.Option(
        False,
        "--flush",
        "-f",
        help="Flush cache before running demo"
    )
):
    """Run the cache-aside pattern demonstration"""
    
    # Set global verbose flag
    global VERBOSE
    VERBOSE = verbose
    
    if VERBOSE:
        console.print("[dim]Verbose mode enabled - showing SQL queries and cache keys[/dim]\n")
    
    # Print header
    console.print()
    console.print(Panel.fit(
        "[bold cyan]CACHE-ASIDE PATTERN DEMONSTRATION[/bold cyan]\n"
        "[yellow]Airport Database Query Performance with Caching[/yellow]",
        border_style="cyan",
        box=box.DOUBLE
    ))
    
    # Initialize cache with progress indicator
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console
    ) as progress:
        task = progress.add_task("[cyan]Initializing cache-aside handler...", total=None)
        cache = CacheAside()
        progress.update(task, completed=True)
    
    console.print("[green]✓[/green] Connected to database and cache\n")
    
    # Flush cache if requested
    if flush:
        console.print("[yellow]🧹 Flushing cache...[/yellow]")
        try:
            cache.cache.flush_all()
            console.print("[green]✓[/green] Cache flushed successfully\n")
        except Exception as e:
            console.print(f"[red]❌ Error flushing cache: {e}[/red]\n")
    
    # Track all query statistics
    stats = []
    
    # Monkey patch to collect stats
    original_execute = cache.execute_query
    def tracked_execute(*args, **kwargs):
        results, source, latency = original_execute(*args, **kwargs)
        stats.append({'source': source, 'latency': latency})
        return results, source, latency
    cache.execute_query = tracked_execute
    
    # Define demo steps
    demo_steps = [
        ("Simple Queries", lambda: demo_simple_queries(cache)),
        ("Medium Queries", lambda: demo_medium_queries(cache)),
        ("Advanced Queries", lambda: demo_advanced_queries(cache)),
        ("Cache Invalidation", lambda: demo_cache_invalidation(cache)),
        ("Summary Statistics", lambda: demo_summary_statistics(stats)),
        ("Performance Comparison", lambda: demo_performance_comparison(cache)),
    ]
    
    try:
        if interactive:
            # Interactive mode - run step by step
            console.print("[bold yellow]Interactive Mode:[/bold yellow] Press Enter to continue after each step\n")
            
            for step_name, step_func in demo_steps:
                console.print(f"[bold]→ Next: {step_name}[/bold]")
                if not Confirm.ask("Continue?", default=True):
                    console.print("[yellow]Skipping...[/yellow]")
                    continue
                
                step_func()
                console.print()
        else:
            # Automatic mode - run all steps with progress bar
            console.print("[bold green]Automatic Mode:[/bold green] Running all demo steps\n")
            
            for step_name, step_func in tqdm(demo_steps, desc="Demo Progress", unit="step"):
                step_func()
                time.sleep(0.5)  # Brief pause for readability
        
        # Final summary
        print_section("DEMO COMPLETE")
        console.print("\n[green]✅ All queries executed successfully![/green]\n")
        
        # Key takeaways in a nice table
        takeaways_table = Table(title="💡 Key Takeaways", box=box.ROUNDED, show_header=False)
        takeaways_table.add_column("", style="cyan")
        takeaways_table.add_row("• Cache hits are significantly faster than database queries")
        takeaways_table.add_row("• Queries that read millions of rows gain the most (1,000x or more)")
        takeaways_table.add_row("• Cache invalidation allows for data freshness control")
        takeaways_table.add_row("• TTL can be tuned based on data volatility")
        console.print(takeaways_table)
        
    except KeyboardInterrupt:
        console.print("\n[yellow]⚠ Demo interrupted by user[/yellow]")
    except Exception as e:
        console.print(f"\n[red]❌ Error during demo: {e}[/red]")
        import traceback
        traceback.print_exc()
    
    finally:
        # Cleanup
        console.print("\n[cyan]🧹 Cleaning up connections...[/cyan]")
        cache.close()
        console.print("[green]✓[/green] Connections closed\n")


if __name__ == "__main__":
    app()
