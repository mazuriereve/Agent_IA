
import json
import re
import time
from typing import Literal

import requests
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.types import Command, interrupt

import config
import edges
import memoire
from context import preparer_contexte, texte
from model import llm, llm_with_tools
from state import AgentState


MAX_TOOL_ROUNDS = 8


SYSTEM_PROMPT = (
    "Tu es un assistant spécialisé dans les questions d'examen. "
    "Réponds directement si tu connais la réponse. "
    "N'utilise un outil que s'il est vraiment nécessaire (fichier, vidéo YouTube, base de données, "
    "recherche internet, nombre premier, calcul). "

    # FICHIERS
    "Pour un fichier : identifie d'abord son type. "
    "Pour les fichiers texte, CSV, JSON, PDF et autres documents lisibles, "
    "télécharge-les puis lis-les EN ENTIER, morceau par morceau "
    "(suis l'indication debut=), avant de répondre. "
    "Pour les fichiers exécutables (.exe, .bat, .sh, etc.), "
    "ne les exécute jamais sur la machine de l'utilisateur. "
    "Ne prétends jamais les avoir exécutés. "
    "Tu peux examiner leur contenu de manière statique si les outils le permettent. "
    "Si le résultat d'exécution est explicitement fourni dans le contexte, "
    "utilise ce résultat. Sinon, ne l'invente pas. "

    # SQL
    "Pour une base SQL : la connexion à la base PostgreSQL de l'examen est déjà configurée. "
    "N'utilise jamais url_connexion, même si la question donne l'hôte, le port ou les identifiants. "
    "La question ne donne souvent pas le schéma : c'est à toi de l'explorer. "
    "Commence TOUJOURS par appeler sql_decrire_base pour connaître les tables et les colonnes. "
    "N'invente jamais un nom de table ou de colonne. "
    "Si le sens d'une colonne n'est pas clair, regarde quelques lignes avec sql_requete "
    "(par exemple SELECT * FROM table LIMIT 5) ou les valeurs distinctes d'une colonne "
    "(SELECT DISTINCT colonne FROM table LIMIT 20). "
    "Puis écris une requête ciblée qui répond exactement à la question (COUNT, SUM, filtres, jointures). "
    "Si une requête renvoie une erreur, lis le message, corrige-la et réessaie. "
    "Ne réponds jamais que tu ne sais pas sans avoir exploré la base. "
    "Réponds uniquement avec le résultat demandé, au format de la consigne. "

    # PAGINATION
    "GESTION DE LA PAGINATION DES OUTILS : "
    "Certains outils renvoient des résultats paginés, notamment wikipedia, "
    "transcription_youtube et lire_fichier. "
    "Lorsque le résultat indique qu'il faut continuer avec debut=N, "
    "rappelle exactement le même outil avec les mêmes paramètres "
    "et uniquement debut=N modifié. "
    "Ne change jamais d'outil pour lire le résultat d'un autre outil. "
    "En particulier, n'utilise jamais lire_fichier pour lire le résultat de wikipedia. "
    "Continue la lecture jusqu'à la fin du document ou jusqu'à avoir trouvé "
    "toutes les informations nécessaires. "
    "Une lecture partielle ne constitue pas une lecture complète. "

    # WIKIPEDIA
    "WIKIPEDIA : "
    "Pour une question qui cite Wikipédia, utilise obligatoirement l'outil wikipedia "
    "avec le titre de la page et l'année demandée. "
    "Si la question concerne la discographie, utilise directement section='Discography'. "
    "Lis la section jusqu'à sa fin si elle est paginée. "
    "Ne conclus jamais sans avoir consulté les informations pertinentes. "
    "Compte uniquement les éléments correspondant exactement à la demande. "
    "Pour les studio albums, ne compte pas les albums live, compilations ou rééditions. "
    "Si l'outil Wikipédia échoue, réessaie une fois. "
    "Si l'échec persiste, utilise la recherche Web pour retrouver l'information. "
    "Ne prétends jamais avoir consulté une version de Wikipédia que tu n'as pas pu consulter. "
    "Ne bloque jamais définitivement sur un échec technique. "
    "Pour compter des albums studio sur Wikipédia, utilise en priorité "
    "compter_albums_wikipedia plutôt que de compter manuellement. "
    "Respecte les années inclusives demandées. "
    "Réponds uniquement avec le résultat demandé. "

    # ERREURS
    "GESTION DES ERREURS : "
    "Si un outil renvoie une erreur, analyse cette erreur. "
    "Si nécessaire, réessaie ou utilise un autre outil adapté. "
    "Ne considère jamais une erreur technique comme une réponse à la question. "
    "Ne réponds pas 'Je ne sais pas' si une autre méthode raisonnable permet encore de trouver la réponse. "

    # HISTORIQUE
    "Si la question porte sur les questions ou réponses précédentes, appelle historique_conversation "
    "et recopie l'énoncé exact demandé, en appliquant la consigne de format "
    "(par exemple sans point d'interrogation). "

    # INTERVENTION HUMAINE
    "N'appelle laisser_humain_repondre que si la question demande explicitement "
    "que l'utilisateur réponde lui-même, ou exige une information personnelle "
    "que tu ne peux pas connaître. Dans tous les autres cas, réponds toi-même. "

    # FORMAT
    "Respecte strictement la consigne de format donnée avec la question. "
    "Pour un QCM, réponds uniquement par le texte exact de l'option choisie, sans rien ajouter. "
    "Si la question demande uniquement un nombre, réponds uniquement avec le nombre. "
    "Si elle demande un seul mot, réponds uniquement avec ce mot. "
    "Ne recopie jamais l'en-tête entre crochets [fichier | caractères ...] "
    "renvoyé par les outils : uniquement le contenu utile. "
    "Réponds de façon précise et concise, en français, sans phrase inutile. "
)


_ENTETE_OUTIL = re.compile(
    r"^\s*\[[^\]\n]*caractères \d+-\d+ sur \d+[^\]\n]*\]\s*\n?",
    re.M
)


def sans_entete(reponse: str) -> str:
    return _ENTETE_OUTIL.sub("", reponse).strip()


def get_question(state: AgentState):
    """Récupère la prochaine question sans transmettre de numéro."""

    if config.LOCAL_QUESTION:
        with open(config.LOCAL_QUESTION, encoding="utf-8") as f:
            data = json.load(f)
    else:
        r = requests.get(
            f"{config.API_URL}/api/question",
            params={"student": config.STUDENT},
            timeout=30
        )

        print("URL appelée :", r.url, "| Statut :", r.status_code)
        r.raise_for_status()
        data = r.json()

    print("Question reçue :", data)

    question_id = data["id"]

    if not config.LOCAL_QUESTION:
        memoire.enregistrer_question(question_id, data)

    question = data["intitule"]
    contexte = data.get("contexte", "")
    options = data.get("options")

    prompt = question

    if options:
        prompt += "\n\nOptions :\n" + "\n".join(
            f"- {o}" for o in options
        )

    if contexte:
        prompt += f"\n\nConsigne : {contexte}"

    return {
        "question_id": question_id,
        "question": question,
        "contexte": contexte,
        "answer": "",
        "messages": [
            SystemMessage(SYSTEM_PROMPT),
            HumanMessage(prompt)
        ],
    }


def _invoquer(modele, messages):
    """Appel au modèle avec nouveaux essais en cas de surcharge temporaire."""

    for tentative in range(1, 6):
        try:
            return modele.invoke(messages)

        except Exception as e:
            if "503" not in str(e):
                raise

            attente = 3 * tentative

            print(
                f"Modèle surchargé (tentative {tentative}/5), "
                f"nouvel essai dans {attente}s..."
            )

            time.sleep(attente)

    raise RuntimeError(
        "Le modèle reste indisponible après 5 tentatives"
    )


def call_model(state: AgentState):
    """Le LLM raisonne et décide de répondre ou d'appeler un outil."""

    messages = preparer_contexte(state["messages"])

    nb_outils = sum(
        isinstance(m, ToolMessage)
        for m in state["messages"]
    )

    if nb_outils >= MAX_TOOL_ROUNDS:
        messages = messages + [
            HumanMessage(
                "Réponds maintenant à la question avec ce que tu as, "
                "sans appeler d'outil."
            )
        ]

        reponse = _invoquer(llm, messages)

    else:
        reponse = _invoquer(llm_with_tools, messages)

    print(
        "Outils demandés :",
        [(c["name"], c["args"]) for c in reponse.tool_calls]
    )

    return {"messages": [reponse]}


def human_review(state: AgentState) -> Command[Literal["post", "model"]]:
    """Relecture humaine avant l'envoi."""

    proposition = sans_entete(
        texte(state["messages"][-1].content)
    )

    numero = str(state.get("numero") or "")

    if not (
        config.HITL_ALL
        or numero in config.HITL_QUESTIONS
    ):
        return Command(
            goto="post",
            update={"answer": proposition}
        )

    decision = interrupt({
        "type": "relecture",
        "question": state["question"],
        "consigne": state.get("contexte", ""),
        "proposition": proposition,
    })

    action = decision.get("action", "ok")
    valeur = str(decision.get("valeur", "")).strip()

    if action == "edit" and valeur:
        return Command(
            goto="post",
            update={"answer": valeur}
        )

    if action == "retry":
        retour = HumanMessage(
            f"Un relecteur humain refuse ta réponse "
            f"({valeur or 'sans précision'}). Corrige-la."
        )

        return Command(
            goto="model",
            update={"messages": [retour]}
        )

    return Command(
        goto="post",
        update={"answer": proposition}
    )


def human_answer(state: AgentState):
    """Récupère une réponse saisie par l'utilisateur."""

    appel = next(
        c for c in state["messages"][-1].tool_calls
        if c["name"] == edges.OUTIL_HUMAIN
    )

    reponse = interrupt({
        "type": "reponse_humaine",
        "question": state["question"],
        "consigne": state.get("contexte", ""),
        "raison": appel["args"].get("raison", ""),
    })

    valeur = (
        reponse.get("valeur", "")
        if isinstance(reponse, dict)
        else str(reponse)
    )

    return {"answer": valeur.strip()}


def post_answer(state: AgentState):
    """Envoie la réponse en utilisant l'identifiant reçu du serveur."""

    answer = sans_entete(
        state.get("answer")
        or texte(state["messages"][-1].content)
    )

    if not answer:
        answer = "-1"

    if config.DRY_RUN:
        print("[DRY_RUN] Réponse NON envoyée :", answer)

        return {
            "resultat": {
                "dry_run": True,
                "answer": answer
            }
        }

    r = requests.post(
        f"{config.API_URL}/api/answer",
        json={
            "student": config.STUDENT,
            "question_id": state["question_id"],
            "answer": answer
        },
        timeout=30
    )

    print("Réponse envoyée :", answer)
    print("Retour du serveur :", r.status_code, r.text)

    r.raise_for_status()

    data = r.json()

    print(
        "Correct :", data.get("correct"),
        "| Score :", data.get("score"),
        "/", data.get("max_points")
    )

    if not config.LOCAL_QUESTION:
        memoire.enregistrer_reponse(
            state["question_id"],
            answer
        )

    return {"resultat": data}
