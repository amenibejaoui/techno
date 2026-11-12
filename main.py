"""Veille techno automatique : RSS -> LLM (Groq) -> digest par email, orchestré avec LangGraph."""
import os, json, re, time, html, smtplib, ssl
from datetime import datetime, timedelta, timezone
from typing import TypedDict, List, Literal
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import feedparser
from groq import Groq, NotFoundError
from pydantic import BaseModel, ValidationError
from langgraph.graph import StateGraph, END

# --- Secrets : fournis par GitHub Actions via les variables d'environnement ---
def get_secret(name):
    return os.environ.get(name)

GROQ_API_KEY = get_secret("GROQ_API_KEY")
if not GROQ_API_KEY:
    raise SystemExit("GROQ_API_KEY manquante (Settings > Secrets and variables > Actions)")
EMAIL_SENDER = get_secret("EMAIL_SENDER")               # optionnel : ton adresse Gmail
EMAIL_PASSWORD = get_secret("EMAIL_PASSWORD")           # optionnel : mot de passe d'application
EMAIL_RECIPIENT = get_secret("EMAIL_RECIPIENT") or EMAIL_SENDER
SMTP_HOST, SMTP_PORT = "smtp.gmail.com", 465

# --- Paramètres modifiables ---
MODEL = "openai/gpt-oss-120b"   # alternative : "qwen/qwen3.6-27b". Les modèles Groq changent : voir la cellule de vérification ci-dessous
HOURS_BACK = 48
MAX_PER_SOURCE = 15
MIN_SCORE = 3
MAX_ARTICLES = 10
SEEN_FILE = "seen.json"

INTERESTS = """
LLM, agents IA, RAG, LangChain/LangGraph, fine-tuning, évaluation de modèles,
MLOps, outils open-source pour développeurs, sécurité de l'IA, nouveaux modèles et benchmarks.
"""

THEMES = ["LLM & Modèles", "Agents & RAG", "MLOps & Outils", "Recherche", "Sécurité", "Autre"]

client = Groq(api_key=GROQ_API_KEY)
print("Configuration OK")

SOURCES = {
    "arXiv cs.CL":      "https://rss.arxiv.org/rss/cs.CL",
    "arXiv cs.AI":      "https://rss.arxiv.org/rss/cs.AI",
    "Hacker News":      "https://hnrss.org/frontpage?points=150",
    "HuggingFace Blog": "https://huggingface.co/blog/feed.xml",
}
print(f"{len(SOURCES)} sources configurées")

class State(TypedDict):
    articles: List[dict]
    all_new_links: List[str]
    digest: str          # version HTML de l'email
    digest_text: str     # version texte brut (repli)

def call_llm_json(system: str, user: str, retries: int = 4) -> dict:
    """Appelle Groq et renvoie un dict JSON. Réessaie avec attente exponentielle en cas d'erreur."""
    for attempt in range(retries):
        try:
            resp = client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                response_format={"type": "json_object"},
                temperature=0.2,
            )
            return json.loads(resp.choices[0].message.content)
        except NotFoundError:
            # Inutile de réessayer : le modèle n'existe plus chez Groq
            raise RuntimeError(
                f"Modèle introuvable : '{MODEL}'. Lance la cellule 'modèles disponibles' "
                "et copie un identifiant dans la variable MODEL."
            )
        except Exception as e:
            wait = 2 ** (attempt + 1)
            print(f"  ⚠️ Erreur LLM ({type(e).__name__}), nouvel essai dans {wait}s")
            time.sleep(wait)
    raise RuntimeError("Le LLM n'a pas répondu après plusieurs essais")


def clean_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()

def parse_date(entry):
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


def fetch_articles(state: State) -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=HOURS_BACK)
    articles = []
    for source, url in SOURCES.items():
        feed = feedparser.parse(url, agent="veille-techno/1.0")
        count = 0
        for e in feed.entries:
            date = parse_date(e)
            # Les flux arXiv ne contiennent que la dernière fournée : pas de filtre de date
            if date and date < cutoff and not source.startswith("arXiv"):
                continue
            articles.append({
                "source": source,
                "title": clean_html(e.get("title", "")),
                "link": e.get("link", ""),
                "content": clean_html(e.get("summary", ""))[:1500],
                "published": date.isoformat() if date else None,
            })
            count += 1
            if count >= MAX_PER_SOURCE:
                break
        print(f"  {source}: {count} articles (entrées dans le flux : {len(feed.entries)})")
        if not feed.entries:
            print(f"    ⚠️ flux vide ou inaccessible (statut HTTP : {feed.get('status', 'inconnu')})")
    print(f"[fetch] {len(articles)} articles récupérés")
    return {"articles": articles}

def load_seen() -> set:
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE) as f:
            return set(json.load(f))
    return set()


def dedupe_articles(state: State) -> dict:
    seen = load_seen()
    unique, links_this_run = [], set()
    for a in state["articles"]:
        if not a["link"] or a["link"] in seen or a["link"] in links_this_run:
            continue
        links_this_run.add(a["link"])
        unique.append(a)
    print(f"[dedupe] {len(unique)} nouveaux articles (sur {len(state['articles'])})")
    return {"articles": unique, "all_new_links": list(links_this_run)}

FILTER_SYSTEM = f"""Tu es un assistant de veille technologique.
Centres d'intérêt de l'utilisateur : {INTERESTS}
On te donne une liste d'articles (id, titre, extrait). Note chacun de 1 (hors sujet) à 5 (très pertinent et important).
Réponds UNIQUEMENT en JSON : {{"scores": [{{"id": 0, "score": 4}}, ...]}}"""


def filter_articles(state: State) -> dict:
    articles = state["articles"]
    scored = []
    BATCH = 20
    for start in range(0, len(articles), BATCH):
        batch = articles[start:start + BATCH]
        listing = "\n".join(
            f"{i}. {a['title']} — {a['content'][:200]}" for i, a in enumerate(batch)
        )
        result = call_llm_json(FILTER_SYSTEM, listing)
        for item in result.get("scores", []):
            try:
                idx, score = int(item["id"]), int(item["score"])
                if 0 <= idx < len(batch):
                    scored.append({**batch[idx], "score": score})
            except (KeyError, ValueError, TypeError):
                continue
        time.sleep(1)  # politesse envers la limite de débit

    kept = [a for a in scored if a["score"] >= MIN_SCORE]
    kept.sort(key=lambda a: a["score"], reverse=True)
    kept = kept[:MAX_ARTICLES]
    print(f"[filter] {len(kept)} articles retenus (score >= {MIN_SCORE})")
    return {"articles": kept}

class ArticleSummary(BaseModel):
    summary: str
    theme: Literal["LLM & Modèles", "Agents & RAG", "MLOps & Outils", "Recherche", "Sécurité", "Autre"]


SUMMARY_SYSTEM = f"""Tu résumes des articles tech pour une veille quotidienne.
Réponds UNIQUEMENT en JSON avec deux champs :
- "summary" : résumé en français, 2 phrases maximum, factuel, sans formule d'introduction.
- "theme" : exactement une valeur parmi {THEMES}."""


def summarize_articles(state: State) -> dict:
    out = []
    for i, a in enumerate(state["articles"], 1):
        user = f"Titre : {a['title']}\nSource : {a['source']}\nExtrait : {a['content']}"
        parsed = None
        for _ in range(3):
            try:
                parsed = ArticleSummary(**call_llm_json(SUMMARY_SYSTEM, user))
                break
            except (ValidationError, TypeError) as e:
                print(f"  ⚠️ Format invalide, nouvel essai ({type(e).__name__})")
        if parsed is None:
            parsed = ArticleSummary(summary=a["content"][:200], theme="Autre")
        out.append({**a, "summary": parsed.summary, "theme": parsed.theme})
        print(f"  [{i}/{len(state['articles'])}] {a['title'][:60]}")
        time.sleep(1)
    print(f"[summarize] {len(out)} articles résumés")
    return {"articles": out}

def compose_digest(state: State) -> dict:
    today = datetime.now().strftime("%d/%m/%Y")
    by_theme = {}
    for a in state["articles"]:
        by_theme.setdefault(a["theme"], []).append(a)

    h = ['<div style="font-family:Arial,sans-serif;max-width:640px">',
         f'<h2>📰 Veille techno du {today}</h2>']
    t = [f"Veille techno du {today}", ""]

    for theme in THEMES:
        if theme not in by_theme:
            continue
        h.append(f'<h3 style="color:#1a56db;border-bottom:1px solid #ddd;padding-bottom:4px">{html.escape(theme)}</h3>')
        t.append(theme.upper())
        for a in by_theme[theme]:
            title = html.escape(a["title"])
            link = html.escape(a["link"], quote=True)
            h.append(
                f'<p style="font-size:14px;margin:10px 0"><a href="{link}"><b>{title}</b></a> '
                f'<span style="color:#888">({html.escape(a["source"])})</span><br>'
                f'{html.escape(a["summary"])}</p>'
            )
            t.append(f"- {a['title']} ({a['source']})\n  {a['summary']}\n  {a['link']}")
        t.append("")

    h.append("</div>")
    print(f"[compose] digest composé ({len(state['articles'])} articles)")
    return {"digest": "".join(h), "digest_text": "\n".join(t)}

def smtp_connect():
    # Essaie 587 (STARTTLS) puis 465 (SSL). Renvoie une connexion authentifiée.
    ctx = ssl.create_default_context()
    errors = []
    for port in (587, 465):
        try:
            if port == 587:
                server = smtplib.SMTP(SMTP_HOST, port, timeout=30)
                server.starttls(context=ctx)
            else:
                server = smtplib.SMTP_SSL(SMTP_HOST, port, timeout=30, context=ctx)
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            return server
        except smtplib.SMTPAuthenticationError:
            raise  # inutile d'essayer l'autre port : c'est le mot de passe
        except Exception as e:
            errors.append(f"port {port} : {type(e).__name__}: {e}")
    raise ConnectionError(" | ".join(errors))


def send_digest(state: State) -> dict:
    if not (EMAIL_SENDER and EMAIL_PASSWORD and EMAIL_RECIPIENT):
        print("[send] Email non configuré : affichage local\n")
        print(state["digest_text"])
        return {}

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"📰 Veille techno du {datetime.now().strftime('%d/%m/%Y')}"
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECIPIENT
    msg.attach(MIMEText(state["digest_text"], "plain", "utf-8"))
    msg.attach(MIMEText(state["digest"], "html", "utf-8"))

    try:
        server = smtp_connect()
        server.sendmail(EMAIL_SENDER, [EMAIL_RECIPIENT], msg.as_string())
        server.quit()
        print(f"[send] Digest envoyé à {EMAIL_RECIPIENT} ✅")
        return {}
    except Exception as e:
        # Sauvegarde de secours, puis échec visible dans GitHub Actions (rien n'est marqué comme vu)
        with open("digest.html", "w", encoding="utf-8") as f:
            f.write(state["digest"])
        print(f"[send] ❌ Envoi impossible : {e}")
        print("       Digest sauvegardé dans digest.html.")
        raise

def save_seen(state: State) -> dict:
    seen = load_seen() | set(state.get("all_new_links", []))
    with open(SEEN_FILE, "w") as f:
        json.dump(sorted(seen), f, indent=2)
    print(f"[save_seen] {len(seen)} liens mémorisés")
    return {}

def route_after_dedupe(state: State) -> str:
    return "filter" if state["articles"] else "end"

def route_after_filter(state: State) -> str:
    return "summarize" if state["articles"] else "save_seen"


graph = StateGraph(State)

graph.add_node("fetch", fetch_articles)
graph.add_node("dedupe", dedupe_articles)
graph.add_node("filter", filter_articles)
graph.add_node("summarize", summarize_articles)
graph.add_node("compose", compose_digest)
graph.add_node("send", send_digest)
graph.add_node("save_seen", save_seen)

graph.set_entry_point("fetch")
graph.add_edge("fetch", "dedupe")
graph.add_conditional_edges("dedupe", route_after_dedupe, {"filter": "filter", "end": END})
graph.add_conditional_edges("filter", route_after_filter, {"summarize": "summarize", "save_seen": "save_seen"})
graph.add_edge("summarize", "compose")
graph.add_edge("compose", "send")
graph.add_edge("send", "save_seen")
graph.add_edge("save_seen", END)

app = graph.compile()

def main():
    final = app.invoke({"articles": [], "all_new_links": [], "digest": "", "digest_text": ""})
    print("Terminé.")
    return final


if __name__ == "__main__":
    main()
