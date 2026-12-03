
"""Gestion du contexte du modèle."""

import re
from langchain_core.messages import ToolMessage

MAX_SORTIE_OUTIL = 8000
MAX_ANCIENNE_SORTIE = 2500


def texte(content) -> str:
    """Convertit le contenu d'un message en texte."""
    if isinstance(content, str):
        return content

    return "".join(
        b.get("text", "") if isinstance(b, dict) else str(b)
        for b in content
    )


def tronquer(contenu: str, max_chars: int = MAX_SORTIE_OUTIL) -> str:
    """Tronque un contenu trop long en conservant son début et sa fin."""
    if len(contenu) <= max_chars:
        return contenu

    moitie = max_chars // 2
    coupes = len(contenu) - 2 * moitie

    return (
        f"{contenu[:moitie]}\n"
        f"[... {coupes} caractères coupés ...]\n"
        f"{contenu[-moitie:]}"
    )


def nettoyer_sortie(
    contenu: str,
    max_chars: int = MAX_SORTIE_OUTIL
) -> str:
    """Nettoie et tronque les sorties des outils."""

    if re.search(r"<(html|body|div|script|style|p|a)\b", contenu, re.I):
        contenu = re.sub(
            r"<(script|style)\b.*?</\1>",
            " ",
            contenu,
            flags=re.S | re.I
        )
        contenu = re.sub(r"<[^>]+>", " ", contenu)

    contenu = re.sub(r"[ \t]+", " ", contenu)
    contenu = re.sub(r"\n\s*\n+", "\n\n", contenu).strip()

    return tronquer(contenu, max_chars)


def preparer_contexte(messages: list) -> list:
    """Prépare le contexte sans modifier les messages originaux."""

    debut_dernier_tour = len(messages)

    while (
        debut_dernier_tour > 0
        and isinstance(messages[debut_dernier_tour - 1], ToolMessage)
    ):
        debut_dernier_tour -= 1

    resultat = []

    for i, m in enumerate(messages):

        if isinstance(m, ToolMessage) and i < debut_dernier_tour:
            contenu = texte(m.content)

            m = m.model_copy(
                update={
                    "content": nettoyer_sortie(
                        contenu,
                        MAX_ANCIENNE_SORTIE
                    )
                }
            )

        resultat.append(m)

    return resultat
