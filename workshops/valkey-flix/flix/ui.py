"""HTML for poster rows and the movie header, in TMDB's layout and the Valkey palette.

Every value from Valkey or the dataset is escaped here, at the point it enters
HTML; poster URLs come only from catalog.poster_url, which accepts TMDB paths.
"""

from __future__ import annotations

from html import escape

from .catalog import Card, poster_url

CSS = """
<style>
:root { --vk-blue:#6983ff; --vk-indigo:#30176e; --vk-lavender:#bcb5e7; --vk-candy:#e0a2af; --vk-ink:#f7fbfe; }
.block-container { padding-top: 1.2rem; max-width: 1400px; }
.vf-hero { border-radius: 18px; padding: 2.2rem 2.4rem; margin-bottom: 1.2rem;
  background: radial-gradient(circle at 85% 20%, rgba(224,162,175,.25), transparent 40%),
              linear-gradient(135deg, #1a2026 0%, #30176e 58%, #6983ff 100%); }
.vf-hero h1 { margin: 0; font-size: 2.4rem; color: #fff; }
.vf-hero p { margin: .4rem 0 0; color: #dfe4ff; font-size: 1.05rem; }
.vf-promo { margin-top: .9rem; display: inline-block; padding: .35rem .8rem; border-radius: 999px;
  background: rgba(255,255,255,.14); color: #fff; font-size: .9rem; }
.vf-row-title { display: flex; align-items: baseline; gap: .6rem; margin: 1.1rem 0 .4rem; }
.vf-row-title h3 { margin: 0; font-size: 1.25rem; }
.vf-row-title span { font-size: .8rem; color: var(--vk-lavender); }
.vf-row { display: flex; gap: 14px; overflow-x: auto; padding: 4px 2px 14px; scrollbar-width: thin; }
.vf-card { flex: 0 0 150px; text-decoration: none !important; color: var(--vk-ink) !important; }
.vf-card .poster { position: relative; width: 150px; height: 225px; border-radius: 10px; overflow: hidden;
  background: #1d2140; box-shadow: 0 2px 8px rgba(0,0,0,.35); transition: transform .15s ease; }
.vf-card:hover .poster { transform: translateY(-3px); box-shadow: 0 8px 20px rgba(105,131,255,.35); }
.vf-card img { width: 100%; height: 100%; object-fit: cover; display: block; }
.vf-card .noposter { display: grid; place-items: center; height: 100%; padding: 10px; text-align: center; color: var(--vk-lavender); }
.vf-score { position: absolute; left: 8px; bottom: 8px; width: 38px; height: 38px;
  border-radius: 50%; background: #141829; display: flex; align-items: center; justify-content: center;
  font-size: .78rem; font-weight: 700; white-space: nowrap; }
.vf-score sup { font-size: .5rem; margin-left: 1px; }
.vf-score::before { content: ""; position: absolute; inset: 3px; border-radius: 50%;
  background: conic-gradient(var(--ring) calc(var(--pct) * 1%), rgba(255,255,255,.12) 0); 
  -webkit-mask: radial-gradient(circle, transparent 12px, #000 13px); mask: radial-gradient(circle, transparent 12px, #000 13px); }
.vf-card .meta { padding: 8px 2px 0; }
.vf-card .meta b { display: block; font-size: .9rem; line-height: 1.25; }
.vf-card .meta small { color: var(--vk-lavender); }
.vf-badge { position: absolute; top: 6px; right: 6px; padding: 1px 7px; border-radius: 999px; font-size: .72rem;
  font-weight: 700; background: var(--vk-blue); color: #fff; }
.vf-empty { padding: 1rem 1.2rem; border: 1px dashed rgba(188,181,231,.45); border-radius: 12px; color: var(--vk-lavender); }
.vf-detail { position: relative; border-radius: 18px; overflow: hidden; margin-bottom: 1rem; }
.vf-detail .bg { position: absolute; inset: 0; background-size: cover; background-position: center; filter: blur(18px) brightness(.45); transform: scale(1.15); }
.vf-detail .fg { position: relative; display: flex; gap: 2rem; padding: 2rem; background: linear-gradient(90deg, rgba(20,24,41,.92), rgba(48,23,110,.55)); }
.vf-detail img { width: 260px; border-radius: 12px; box-shadow: 0 10px 30px rgba(0,0,0,.5); }
.vf-detail h1 { margin: 0; color: #fff; }
.vf-detail h1 small { font-weight: 400; color: var(--vk-lavender); }
.vf-detail .facts { color: #dfe4ff; margin: .3rem 0 1rem; }
.vf-detail .tagline { font-style: italic; color: var(--vk-lavender); }
.vf-detail .overview { max-width: 60rem; line-height: 1.6; color: #f7fbfe; }
.vf-attribution { margin-top: 2rem; font-size: .8rem; color: var(--vk-lavender); }
@media (max-width: 760px) { .vf-detail .fg { flex-direction: column; } .vf-detail img { width: 180px; } }
</style>
"""


def ring_color(score: float) -> str:
    return "#21d07a" if score >= 7 else "#d2d531" if score >= 4 else "#db2360"


def card(c: Card, badge: str | None = None) -> str:
    poster = f'<img src="{escape(c.poster)}" alt="" loading="lazy">' if c.poster else f'<div class="noposter">{escape(c.title)}</div>'
    score = ""
    if c.score is not None:
        pct = round(c.score * 10)
        score = f'<div class="vf-score" style="--pct:{pct};--ring:{ring_color(c.score)}">{pct}<sup>%</sup></div>'
    tag = f'<span class="vf-badge">{escape(badge)}</span>' if badge else ""
    return (f'<a class="vf-card" href="?movie={c.id}" target="_self">'
            f'<div class="poster">{poster}{tag}{score}</div>'
            f'<div class="meta"><b>{escape(c.title)}</b><small>{escape(c.year)}</small></div></a>')


def row(title: str, cards: list[Card], source: str, badges: dict[int, str] | None = None) -> str:
    badges = badges or {}
    head = f'<div class="vf-row-title"><h3>{escape(title)}</h3><span>{escape(source)}</span></div>'
    if not cards:
        return head
    return head + '<div class="vf-row">' + "".join(card(c, badges.get(c.id)) for c in cards) + "</div>"


def empty(title: str, source: str, hint: str) -> str:
    return (f'<div class="vf-row-title"><h3>{escape(title)}</h3><span>{escape(source)}</span></div>'
            f'<div class="vf-empty">{escape(hint)}</div>')


def hero(movies: int, promo: tuple[str, int] | None) -> str:
    banner = ""
    if promo:
        text, ttl = promo
        left = f" · expires in {ttl} s" if ttl > 0 else ""
        banner = f'<div class="vf-promo">{escape(text)}{escape(left)} <small>(lesson 1)</small></div>'
    return (f'<div class="vf-hero"><h1>Welcome to Valkey Flix.</h1>'
            f'<p>{movies:,} movies to discover. Every row on this page is a Valkey data structure.</p>{banner}</div>')


def detail(movie: dict) -> str:
    big = poster_url(movie.get("poster_path"), "w500")
    bg = poster_url(movie.get("poster_path"), "w780")
    runtime = movie.get("runtime")
    facts = " · ".join(x for x in [
        movie.get("certification"), movie.get("release_date"), movie.get("genres"),
        f"{int(float(runtime)) // 60}h {int(float(runtime)) % 60}m" if runtime and float(runtime) else None,
    ] if x)
    score = movie.get("vote_average")
    user_score = f"User score {round(float(score) * 10)}% · {int(float(movie.get('vote_count', 0))):,} votes" if score else ""
    image = f'<img src="{escape(big)}" alt="">' if big else ""
    background = f' style="background-image:url(\'{escape(bg)}\')"' if bg else ""
    return (f'<div class="vf-detail"><div class="bg"{background}></div><div class="fg">{image}<div>'
            f'<h1>{escape(movie.get("title", ""))} <small>({escape(movie.get("year", ""))})</small></h1>'
            f'<div class="facts">{escape(facts)}</div>'
            f'<div class="facts">{escape(user_score)}</div>'
            f'<p class="tagline">{escape(movie.get("tagline", ""))}</p>'
            f'<h3>Overview</h3><p class="overview">{escape(movie.get("overview", ""))}</p>'
            f'<p class="facts"><b>Director</b> {escape(movie.get("director", ""))}<br><b>Cast</b> {escape(movie.get("cast", ""))}</p>'
            f'</div></div></div>')


ATTRIBUTION = (
    '<div class="vf-attribution">Movie data and posters: <a href="https://www.themoviedb.org/" target="_blank" '
    'rel="noopener">TMDB</a>, via the Kaggle dataset "The Ultimate 1Million Movies Dataset (TMDB + IMDb)". '
    "This product uses the TMDB API but is not endorsed or certified by TMDB.</div>"
)
