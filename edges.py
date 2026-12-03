import re

from state import AgentState

OUTIL_HUMAIN = "laisser_humain_repondre"

# Fichier exécutable + verbe d'exécution dans la question => refus automatique (réponse "-1")
_EXTENSIONS_EXEC = re.compile(r"\.(exe|bat|cmd|sh|msi|ps1|vbs|scr|jar|apk)\b", re.I)
_VERBES_EXEC = re.compile(r"ex[ée]cut|lanc|\brun\b|ouvr", re.I)


def demande_execution(texte: str) -> bool:
    """True si la question demande d'exécuter un fichier exécutable (.exe, .bat, .sh...)."""
    return bool(_EXTENSIONS_EXEC.search(texte) and _VERBES_EXEC.search(texte))


def route_after_get(state: AgentState) -> str:
    """Après 'get' : demande dangereuse -> on poste direct "-1" ; sinon -> model."""
    return "post" if state.get("refus") else "model"


def route_after_model(state: AgentState) -> str:
    """Après 'model' : l'IA passe la main -> human_answer ; outil demandé -> tools ; sinon -> review."""
    dernier = state["messages"][-1]
    if any(c["name"] == OUTIL_HUMAIN for c in dernier.tool_calls):
        return "human_answer"
    if dernier.tool_calls:
        return "tools"
    return "review"
