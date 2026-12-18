from __future__ import annotations

import asyncio
import html
import re
from typing import Any
from urllib.parse import quote

import httpx


def extract_literary_claims(text: str, max_queries: int = 4) -> list[str]:
    """Extract key literary quotes, works, and critic/year claims from an essay for web verification."""
    queries: list[str] = []
    seen: set[str] = set()

    def _add(q: str) -> None:
        cleaned = re.sub(r"\s+", " ", q).strip(" \"“”.,;:()")
        if len(cleaned) < 8:
            return
        key = cleaned.lower()
        if key not in seen and len(queries) < max_queries:
            seen.add(key)
            queries.append(cleaned[:110])

    # 1. Quoted literary passages or critic quotes
    for m in re.finditer(r"[\"“]([^\"”\n]{15,120})[\"”]", text or ""):
        _add(m.group(1))

    # 2. Critic / author / publication year statements
    critic_patterns = [
        r"((?:nhà phê bình|nhà nghiên cứu|học giả|tác giả|nhà văn|nhà thơ)\s+[A-ZÀ-Ỹ][^\n.;!?]{4,65}(?:19\d\d|20\d\d|18\d\d)?)",
        r"((?:tác phẩm|tiểu thuyết|tập thơ|truyện ngắn|cuốn)\s+[A-ZÀ-Ỹ\"“][^\n.;!?]{3,55}(?:19\d\d|20\d\d)?)",
    ]
    for pat in critic_patterns:
        for m in re.finditer(pat, text or ""):
            _add(m.group(1))

    # 3. Fallback: topic line or first non-cover sentence
    if not queries and text:
        for line in text.splitlines():
            s = line.strip()
            if len(s) >= 20 and not re.match(r"^(Họ|MSV|MSSV|Ngày sinh|Chuyên ngành)\b", s, re.I):
                _add(s[:95])
                break

    return queries[:max_queries]


async def _search_wikipedia(client: httpx.AsyncClient, lang: str, query: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    try:
        url = (
            f"https://{lang}.wikipedia.org/w/api.php"
            f"?action=query&list=search&srsearch={quote(query)}&srlimit=2&format=json&utf8=1"
        )
        r = await client.get(url)
        if r.status_code != 200:
            return []
        hits = r.json().get("query", {}).get("search", [])
        for h in hits[:2]:
            title = h.get("title", "")
            if not title:
                continue
            page_url = f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
            sum_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title)}"
            sr = await client.get(sum_url)
            if sr.status_code == 200:
                extract = (sr.json().get("extract") or "").strip()
                if extract:
                    out.append({"title": f"Wikipedia ({lang}): {title}", "uri": page_url, "snippet": extract[:460]})
                    continue
            raw_snip = re.sub(r"<[^>]+>", "", html.unescape(h.get("snippet", ""))).strip()
            if raw_snip:
                out.append({"title": f"Wikipedia ({lang}): {title}", "uri": page_url, "snippet": raw_snip[:340]})
    except Exception:
        return []
    return out


async def _search_ddg_lite(client: httpx.AsyncClient, query: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    try:
        r = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if r.status_code != 200:
            return []
        body = r.text
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', body, flags=re.S | re.I)
        links = re.findall(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', body, flags=re.S | re.I)
        for i, snip_html in enumerate(snippets[:2]):
            snip = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(snip_html))).strip()
            href = links[i][0] if i < len(links) else "https://duckduckgo.com"
            title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(links[i][1]))).strip() if i < len(links) else "Web"
            if snip:
                out.append({"title": title[:80], "uri": href, "snippet": snip[:320]})
    except Exception:
        return []
    return out


async def factcheck_literature_web(text: str, extra_query: str = "") -> dict[str, Any]:
    """Verify literary quotes, authors, publication years, and critics via live web search."""
    queries = extract_literary_claims(text, max_queries=3)
    if extra_query.strip():
        queries.insert(0, extra_query.strip()[:110])
    if not queries:
        return {"online": False, "queries": [], "context_text": "", "sources": []}

    headers = {"User-Agent": "NestorLiteratureAssistant/1.0"}
    all_items: list[dict[str, str]] = []
    seen_titles: set[str] = set()

    try:
        async with httpx.AsyncClient(timeout=7.0, follow_redirects=True, headers=headers) as client:
            tasks = []
            for q in queries[:3]:
                tasks.append(_search_wikipedia(client, "vi", q))
                tasks.append(_search_ddg_lite(client, q))
            results_lists = await asyncio.gather(*tasks, return_exceptions=True)
            for res in results_lists:
                if isinstance(res, list):
                    for item in res:
                        tkey = item.get("title", "")
                        if tkey and tkey not in seen_titles:
                            seen_titles.add(tkey)
                            all_items.append(item)
    except Exception:
        return {"online": False, "queries": queries, "context_text": "", "sources": []}

    if not all_items:
        return {"online": False, "queries": queries, "context_text": "", "sources": []}

    top = all_items[:6]
    context_lines = [f"- [{it['title']}]: {it['snippet']}" for it in top]
    sources = [{"title": it["title"], "uri": it["uri"]} for it in top]
    return {
        "online": True,
        "queries": queries,
        "context_text": "\n".join(context_lines),
        "sources": sources,
    }


async def check_internet_reachable() -> bool:
    headers = {"User-Agent": "NestorLiteratureAssistant/1.0"}
    endpoints = (
        "https://www.google.com/generate_204",
        "https://generativelanguage.googleapis.com/",
        "https://vi.wikipedia.org/wiki/Trang_Ch%C3%ADnh",
    )
    async with httpx.AsyncClient(timeout=3.5, headers=headers, follow_redirects=True) as client:
        for url in endpoints:
            try:
                r = await client.head(url)
                if r.status_code < 500:
                    return True
            except Exception:
                continue
    return False
