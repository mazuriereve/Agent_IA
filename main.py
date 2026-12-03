
import config  # doit rester le premier import
import time

if config.MLFLOW_URI:
    import mlflow

    mlflow.set_tracking_uri(config.MLFLOW_URI)
    mlflow.set_experiment(config.MLFLOW_EXPERIMENT)
    mlflow.langchain.autolog()

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

import edges
import node
from state import AgentState
from tools import TOOLS


def build_agent():
    """Agent : récupération de la question, raisonnement, outils et envoi."""

    g = StateGraph(AgentState)

    g.add_node("get", node.get_question)
    g.add_node("model", node.call_model)
    g.add_node("tools", ToolNode(TOOLS, handle_tool_errors=True))
    g.add_node("review", node.human_review)
    g.add_node("human_answer", node.human_answer)
    g.add_node("post", node.post_answer)

    g.add_edge(START, "get")
    g.add_edge("get", "model")

    g.add_conditional_edges(
        "model",
        edges.route_after_model,
        {
            "tools": "tools",
            "review": "review",
            "human_answer": "human_answer",
        }
    )

    g.add_edge("tools", "model")
    g.add_edge("human_answer", "post")
    g.add_edge("post", END)

    return g.compile(checkpointer=InMemorySaver())


def demander_humain(payload: dict) -> dict:

    print("\n" + "=" * 60)

    if payload.get("type") == "reponse_humaine":

        print("L'IA te laisse répondre.")
        print("Question :", payload["question"])
        print("Consigne :", payload["consigne"])

        valeur = ""

        while not valeur.strip():
            valeur = input("Ta réponse : ")

        return {"valeur": valeur}

    print("Question    :", payload["question"])
    print("Consigne    :", payload["consigne"])
    print("Proposition :", payload["proposition"])

    choix = input(
        "[Entrée]=valider | e=corriger | r=refuser : "
    ).strip().lower()

    if choix == "e":
        return {
            "action": "edit",
            "valeur": input("Ta réponse : ")
        }

    if choix == "r":
        return {
            "action": "retry",
            "valeur": input("Pourquoi ? ")
        }

    return {"action": "ok", "valeur": ""}


def traiter_question(app):

    cfg = {
        "recursion_limit": 30,
        "configurable": {
            "thread_id": "exam-session"
        }
    }

    debut = time.perf_counter()

    result = app.invoke(
        {},
        config=cfg
    )

    while "__interrupt__" in result:

        reponse = demander_humain(
            result["__interrupt__"][0].value
        )

        result = app.invoke(
            Command(resume=reponse),
            config=cfg
        )

    duree = time.perf_counter() - debut

    print(f"\nDurée : {duree:.2f} secondes")

    if config.MLFLOW_URI:

        import mlflow

        data = result.get("resultat", {})

        with mlflow.start_run(
            run_name=f"question_{data.get('question_id', 'inconnue')}"
        ):

            mlflow.log_metric("duree_secondes", duree)

            if "score" in data:
                mlflow.log_metric(
                    "score",
                    float(data["score"])
                )

            if "max_points" in data:
                mlflow.log_metric(
                    "score_max",
                    float(data["max_points"])
                )

            if "correct" in data:
                mlflow.log_metric(
                    "correct",
                    int(bool(data["correct"]))
                )

    return result


if __name__ == "__main__":

    config.require_student()

    app = build_agent()

    print(app.get_graph().draw_mermaid())

    print("\nDémarrage de l'examen")

    traiter_question(app)
