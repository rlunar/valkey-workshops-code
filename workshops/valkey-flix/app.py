"""Valkey Flix: a movie streaming app whose every screen is a Valkey data structure.

    uv run --locked streamlit run app.py

Listens on 127.0.0.1:8502 (.streamlit/config.toml). On the workshop instance,
open it at /proxy/8502/ after your code-server address.

Pages: the home page (?), a movie (?movie=<tmdb id>) and search (?q=<text>).
Every panel lists the commands it sent and how long each took, under
"Valkey commands". Panels that read a lesson's ds: keys say which lesson fills them.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from flix import activity, catalog, keys, lessons, ui
from flix.recorder import Valkey
from valkey_client_manager import ValkeyClientManager

st.set_page_config(page_title="Valkey Flix", page_icon=str(Path(__file__).with_name("valkey-icon.svg")), layout="wide")
st.markdown(ui.CSS, unsafe_allow_html=True)


@st.cache_resource
def client():
    """One GLIDE client for the whole app process (Streamlit reruns this script per click)."""
    return ValkeyClientManager(default_port=16379).client


def commands(v: Valkey, section: str) -> None:
    calls = v.in_section(section)
    if not calls:
        return
    total = sum(c.ms for c in calls)
    with st.expander(f"Valkey commands · {len(calls)} round trip{'s' if len(calls) != 1 else ''} · {total:.1f} ms"):
        for c in calls:
            st.code(f"{c.command}\n# {c.ms:.2f} ms" + (f"  ERROR {c.error}" if c.error else ""), language="bash")


def show_row(v: Valkey, title: str, source: str, ids, *, hint: str | None = None, badges=None) -> None:
    with v.section(title):
        if ids:
            st.markdown(ui.row(title, catalog.cards(v, ids), source, badges), unsafe_allow_html=True)
        else:
            st.markdown(ui.empty(title, source, hint or "Nothing here yet."), unsafe_allow_html=True)
    commands(v, title)


def home(v: Valkey, info: dict) -> None:
    with v.section("Welcome"):
        st.markdown(ui.hero(int(info.get("movies", 0)), lessons.promo(v)), unsafe_allow_html=True)
    commands(v, "Welcome")

    with v.section("Popular"):
        ids = catalog.popular(v, 20)
    show_row(v, "Popular", "ZRANGE flix:popular 0 19 REV · sorted set by TMDB popularity", ids)

    with v.section("Continue watching"):
        mine = activity.recent(v)
    show_row(v, "Continue watching", "LRANGE flix:user:42:recent · a list, newest first", mine,
             hint="Open a movie and choose Play: it moves to the front of this list.")

    with v.section("Trending on Valkey Flix"):
        plays = activity.trending(v)
    show_row(v, "Trending on Valkey Flix", "ZRANGE flix:trending REV WITHSCORES · plays from Play clicks",
             [i for i, _ in plays], badges={i: f"{int(s)} ▶" for i, s in plays},
             hint="Every Play adds 1 to the movie's score with ZINCRBY.")

    with v.section("My list"):
        saved = activity.my_list(v)
    show_row(v, "My list", "SMEMBERS flix:user:42:list · a set", saved, hint="Add movies with + My list on a movie page.")

    with v.section("Genres"):
        names = catalog.genre_names(v)
    commands(v, "Genres")
    for slug in ["science-fiction", "animation", "crime", "comedy", "horror"]:
        if slug in names:
            with v.section(names[slug]):
                ids = catalog.popular_in_genre(v, slug, 20)
            show_row(v, names[slug], f"ZINTER flix:popular flix:genre:{slug} WEIGHTS 1 0 · a set ranked by a sorted set", ids)

    st.subheader("From your lessons")
    st.caption("These rows read the keys the Core data structures lessons create. The app never writes them.")
    with v.section("This week's top 10"):
        top = lessons.trending(v)
    show_row(v, "This week's top 10", "ds:top:week · lessons 14-15", [i for i, _ in top or []],
             badges={i: f"{int(s)}" for i, s in top or []}, hint="Lesson 14 creates ds:top:week.")
    with v.section("Recently watched (lesson 11)"):
        recent = lessons.recent(v)
    show_row(v, "Recently watched (lesson 11)", "ds:user:42:recent · lesson 11", recent, hint="Lesson 11 creates ds:user:42:recent.")
    with v.section("Up next (lesson 11)"):
        up_next = lessons.queue(v)
    show_row(v, "Up next (lesson 11)", "ds:user:42:queue · lesson 11", up_next, hint="Lesson 11 creates ds:user:42:queue.")
    with v.section("Science fiction (lesson 13)"):
        scifi = lessons.scifi(v)
    show_row(v, "Science fiction (lesson 13)", "ds:genre:scifi · lesson 13", scifi, hint="Lesson 13 creates ds:genre:scifi.")


def movie_page(v: Valkey, movie_id: int) -> None:
    st.markdown('<a href="?" target="_self">← Home</a>', unsafe_allow_html=True)
    with v.section("Movie"):
        movie = catalog.details(v, movie_id)
    if not movie:
        st.warning(f"Movie {movie_id} is not in the catalog (load_catalog.py loads the most-voted movies).")
        commands(v, "Movie")
        return
    st.markdown(ui.detail(movie), unsafe_allow_html=True)
    commands(v, "Movie")

    play, rent, save, _ = st.columns([1, 1, 1, 3])
    with v.section("Your activity"):
        if play.button("▶ Play", type="primary"):
            activity.play(v, movie_id)
            st.toast("Counted the play: views, recent list, trending, unique viewers and the event stream.")
        if rent.button("Rent for 48 h"):
            activity.rent(v, movie_id)
            st.toast("Rented: one hash field with its own 48-hour TTL.")
        if save.button("+ My list"):
            st.toast("Added to My list." if activity.toggle_list(v, movie_id) else "Removed from My list.")
        mine = activity.mine(v, movie_id)
    a, b, c, d = st.columns(4)
    a.metric("Your views", mine["views"], help=f"GET {keys.views(movie_id)}: an integer string you INCR")
    b.metric("Unique viewers today", mine["unique_today"], help="PFCOUNT of a HyperLogLog, about 12 KB at most")
    left = mine["rental_left"]
    c.metric("Rental", f"{left // 3600} h {left % 3600 // 60} m left" if left else "not rented",
             help=f"HTTL {keys.MY_RENTALS} FIELDS 1 movie:{movie_id}: the field's own TTL")
    d.metric("My list", "yes" if mine["listed"] else "no", help=f"SISMEMBER {keys.MY_LIST} {movie_id}")
    commands(v, "Your activity")

    with v.section("From your lessons"):
        facts = lessons.movie_facts(v, movie_id)
        rental = lessons.rental(v, movie_id)
        settings = lessons.playback_settings(v, movie_id)
    st.subheader("From your lessons")
    if rental:
        quality, ttl = rental
        facts["rental (lesson 8)"] = f"{quality}, {'no expiry' if ttl < 0 else f'{ttl} s left'}"
    if settings:
        facts["playback settings (lessons 9-10)"] = ", ".join(f"{k}={val}" for k, val in sorted(settings.items()))
    if facts:
        st.table({"What": list(facts), "Value": list(facts.values())})
    else:
        st.caption("No lesson has stored anything about this movie yet. The lessons use The Matrix (603), its sequels 604 and 605, Interstellar (157336), Inception (27205) and The Dark Knight (155).")
    commands(v, "From your lessons")


def search_page(v: Valkey, text: str) -> None:
    with v.section("Search"):
        ids = catalog.search(v, text, 18)
    show_row(v, f"Titles starting with “{text}”", f"ZRANGE flix:titles [{text} … BYLEX LIMIT 0 18 · prefix search on a sorted set", ids,
             hint="No title starts with that. Try “the”, “star” or “mat”.")


def sidebar(v: Valkey, info: dict) -> None:
    with st.sidebar:
        st.markdown("## Valkey Flix")
        query = st.text_input("Search titles", value=st.query_params.get("q", ""), placeholder="the mat…")
        if query and query != st.query_params.get("q"):
            st.query_params.clear()
            st.query_params["q"] = query
            st.rerun()
        with v.section("Account"):
            numbers = lessons.account(v)
        st.markdown(f"**Account** · user {keys.USER}")
        if numbers:
            for name, value in numbers.items():
                st.markdown(f"- {name}: **{value}**")
        else:
            st.caption("Lessons 12, 16 and 20-28 add numbers here.")
        commands(v, "Account")
        with v.section("Activity feed"):
            feed = activity.events(v)
        st.markdown("**Activity** · `XREVRANGE flix:events:playback`")
        for entry_id, fields in feed:
            st.caption(f"{entry_id} · user {fields.get('user')} {fields.get('action')} movie {fields.get('movie')}")
        if not feed:
            st.caption("Play a movie to add an event to the stream.")
        commands(v, "Activity feed")
        st.caption(f"Catalog: {int(info.get('movies', 0)):,} movies, loaded {info.get('loaded_at', '?')}")


def main() -> None:
    v = Valkey(client())
    try:
        with v.section("Catalog"):
            info = catalog.info(v)
    except Exception as error:
        st.error(f"Cannot reach Valkey: {error}. Run `uv run --locked python setup_env.py` and check the server (README.md).")
        return
    if not info:
        st.warning("The catalog is empty. Run `uv run --locked python load_catalog.py`, then reload this page.")
        return
    sidebar(v, info)
    movie = st.query_params.get("movie", "")
    if movie.isdigit():
        movie_page(v, int(movie))
    elif st.query_params.get("q"):
        search_page(v, st.query_params["q"])
    else:
        home(v, info)
    st.markdown(ui.ATTRIBUTION, unsafe_allow_html=True)


main()
