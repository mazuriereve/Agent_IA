from langgraph.graph import MessagesState


class AgentState(MessagesState):
    """État partagé entre tous les noeuds.

    MessagesState apporte la clé "messages" (historique, avec un reducer qui AJOUTE).
    """
    numero: str       # numéro de la question à récupérer
    question_id: str
    question: str
    contexte: str
    answer: str       # réponse validée/corrigée par l'humain (prioritaire sur le dernier message)
    resultat: dict    # retour du serveur après le POST (correct, score, ...)
    refus : str
