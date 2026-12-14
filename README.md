# 📰 Veille techno automatique

Agent LangGraph qui lit des flux RSS (arXiv, Hacker News, blogs), élimine les doublons, fait noter la pertinence des articles par un LLM (Groq), les résume en français, les classe par thème et envoie un digest quotidien par email. Exécuté chaque matin par GitHub Actions.

```mermaid
graph TD;
    start([start]) --> fetch
    fetch --> dedupe
    dedupe -- nouveaux articles --> filter
    dedupe -- aucun --> stop([end])
    filter -- pertinents --> summarize
    filter -- aucun --> save_seen
    summarize --> compose
    compose --> send
    send --> save_seen
    save_seen --> stop
```

## Stack
LangGraph · Groq (`openai/gpt-oss-120b`) · Pydantic (sorties structurées) · feedparser · Resend (API email HTTPS) · GitHub Actions

## Pourquoi Resend et pas Gmail ?
Le SMTP (Gmail) est bloqué depuis les runners GitHub Actions : la connexion est coupée avant l'authentification. Une API HTTPS n'a pas ce problème.

## Installation
1. Fork ou clone ce dépôt.
2. Crée une clé Groq (console.groq.com).
3. Crée un compte sur resend.com **avec l'adresse où tu veux recevoir le digest**, puis une clé API (`re_...`).
4. Dans *Settings → Secrets and variables → Actions*, ajoute :
   `GROQ_API_KEY`, `RESEND_API_KEY`, `EMAIL_RECIPIENT` (= l'email de ton compte Resend).
5. Onglet *Actions* → *daily-digest* → *Run workflow* pour tester.

## Personnaliser
Dans `main.py` : `SOURCES` (flux RSS), `INTERESTS` (tes sujets), `MIN_SCORE`, `MAX_ARTICLES`, `MODEL`.

## Lancer en local
```bash
pip install -r requirements.txt
export GROQ_API_KEY=... RESEND_API_KEY=... EMAIL_RECIPIENT=...
python main.py
```
Sans les variables Resend, le digest est simplement affiché dans le terminal.

## Notes
- `seen.json` mémorise les liens déjà traités ; il est commité automatiquement par le workflow.
- Si l'envoi échoue, le job passe en rouge et aucun article n'est marqué comme vu.
