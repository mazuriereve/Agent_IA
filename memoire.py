"""Mémoire entre les questions : historique sauvegardé dans historique.json.

Chaque question démarre avec un historique de messages vide ; ce fichier permet de répondre
aux questions qui portent sur les échanges précédents (« quelle était la première question ? »).

Rattrapage des questions déjà passées, sans modèle ni envoi de réponse :
    python memoire.py 1-5
"""
import json
import os
from pathlib import Path

FICHIER = Path(os.getenv("HISTORIQUE_FILE", "historique.json"))


def _charger() -> dict:
    try:
        return json.loads(FICHIER.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _sauver(h: dict) -> None:
    FICHIER.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding="utf-8")


def enregistrer_question(numero, data: dict) -> None:
    h = _charger()
    e = h.get(str(numero), {})
    e.update({"numero": str(numero), "id": data.get("id"),
              "question": data["intitule"], "contexte": data.get("contexte", "")})
    h[str(numero)] = e
    _sauver(h)


def enregistrer_reponse(numero, answer: str) -> None:
    h = _charger()
    e = h.setdefault(str(numero), {"numero": str(numero)})
    e["reponse"] = answer
    _sauver(h)


def _cle(numero: str):
    return (0, int(numero)) if str(numero).isdigit() else (1, str(numero))


def resume() -> str:
    """Toutes les questions connues, triées par numéro (la n°1 est la première)."""
    h = _charger()
    if not h:
        return "Historique vide : aucune question enregistrée."
    lignes = []
    for e in sorted(h.values(), key=lambda e: _cle(e["numero"])):
        ligne = f"Question n°{e['numero']} : {e.get('question', '(énoncé inconnu)')}"
        if e.get("contexte"):
            ligne += f"\n  Consigne : {e['contexte']}"
        ligne += f"\n  Réponse envoyée : {e['reponse']}" if e.get("reponse") else "\n  (pas de réponse envoyée)"
        lignes.append(ligne)
    return "\n".join(lignes)


if __name__ == "__main__":
    import sys

    import requests

    import config

    if len(sys.argv) < 2:
        print("Usage : python memoire.py 1-5   (ou : python memoire.py 1 2 3)")
        sys.exit(1)
    config.require_student()
    numeros = []
    for arg in sys.argv[1:]:
        if "-" in arg:
            a, b = arg.split("-")
            numeros += [str(i) for i in range(int(a), int(b) + 1)]
        else:
            numeros.append(arg)
    for n in numeros:
        r = requests.get(f"{config.API_URL}/api/question/{n}", params={"student": config.STUDENT}, timeout=30)
        r.raise_for_status()
        enregistrer_question(n, r.json())
        print(f"Question {n} enregistrée : {r.json()['intitule']}")
    print(f"\nTerminé : {len(_charger())} question(s) dans {FICHIER.resolve()}")