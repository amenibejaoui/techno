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
LangGraph · Groq (`openai/gpt-oss-120b`) · Pydantic (sorties structurées) · feedparser · smtplib · GitHub Actions

## Installation
1. Fork ou clone ce dépôt.
2. Crée une clé Groq (console.groq.com) et un **mot de passe d'application Gmail** (myaccount.google.com/apppasswords, validation en 2 étapes requise).
3. Dans *Settings → Secrets and variables → Actions*, ajoute :
   `GROQ_API_KEY`, `EMAIL_SENDER`, `EMAIL_PASSWORD`, `EMAIL_RECIPIENT`.
4. Onglet *Actions* → *daily-digest* → *Run workflow* pour tester.

## Personnaliser
Dans `main.py` : `SOURCES` (flux RSS), `INTERESTS` (tes sujets), `MIN_SCORE`, `MAX_ARTICLES`, `MODEL`.

## Lancer en local
```bash
pip install -r requirements.txt
export GROQ_API_KEY=... EMAIL_SENDER=... EMAIL_PASSWORD=... EMAIL_RECIPIENT=...
python main.py
```
Sans les variables email, le digest est simplement affiché dans le terminal.

## Notes
- `seen.json` mémorise les liens déjà traités ; il est commité automatiquement par le workflow.
- Si l'envoi échoue, le job passe en rouge et aucun article n'est marqué comme vu.
