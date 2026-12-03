import ast
import ipaddress
import mimetypes
import operator
import os
import re
import socket
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from ddgs import DDGS
from langchain_core.tools import tool

import config
import memoire
from context import nettoyer_sortie, tronquer

DOSSIER = config.DOWNLOADS
DOSSIER.mkdir(parents=True, exist_ok=True)
MAX_TELECHARGEMENT = 50 * 1024 * 1024  # 50 Mo
TAILLE_TRANCHE = 3000


# ----------------------------------------------------------------- utilitaires
def _tranche(contenu: str, debut: int, longueur: int, entete: str) -> str:
    """Morceau de texte + infos pour lire la suite (lecture paginée)."""
    longueur = max(1, min(longueur, 6000))
    debut = max(0, debut)
    fin = min(debut + longueur, len(contenu))
    suite = f" Pour la suite, rappelle l'outil avec debut={fin}." if fin < len(contenu) else " (fin du document)"
    return f"[{entete} | caractères {debut}-{fin} sur {len(contenu)}.{suite}]\n{contenu[debut:fin]}"


# ------------------------------------------------------------- recherche web
@tool
def recherche_web(requete: str) -> str:
    """Recherche des informations sur internet (DuckDuckGo). Utile pour un fait, une définition ou une donnée récente."""
    try:
        with DDGS() as ddgs:
            resultats = list(ddgs.text(requete, max_results=5))
    except Exception as e:
        return f"Erreur de recherche : {e}"
    if not resultats:
        return "Aucun résultat."
    return nettoyer_sortie("\n\n".join(f"{r['title']}\n{r['body']}\n{r['href']}" for r in resultats))


# --------------------------------------------------------------- calculatrice
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg,
    ast.UAdd: operator.pos, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv,
}
MAX_EXPOSANT = 1000


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        gauche, droite = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(droite) > MAX_EXPOSANT:
            raise ValueError(f"exposant trop grand (max {MAX_EXPOSANT})")
        return _OPS[type(node.op)](gauche, droite)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("Expression non autorisée")


@tool
def calculatrice(expression: str) -> str:
    """Calcule une expression mathématique, par exemple '(12 + 3) * 4 / 5'."""
    try:
        return str(_eval(ast.parse(expression, mode="eval").body))
    except Exception as e:
        return f"Erreur de calcul : {e}"


# -------------------------------------------------------------- nombre premier
_PETITS_PREMIERS = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)


def _est_premier(n: int) -> bool:
    """Miller-Rabin déterministe (exact pour n < 3,3 x 10^24)."""
    if n < 2:
        return False
    for p in _PETITS_PREMIERS:
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for a in _PETITS_PREMIERS:
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _plus_petit_diviseur(n: int, limite: int = 1_000_000):
    for d in range(2, min(limite, int(n ** 0.5) + 1)):
        if n % d == 0:
            return d
    return None


@tool
def est_premier(n: str) -> str:
    """Dit si un entier est un nombre premier. Passe l'entier sous forme de texte, par exemple '97'."""
    try:
        valeur = int(str(n).replace(" ", "").replace("_", ""))
    except ValueError:
        return f"Erreur : '{n}' n'est pas un entier."
    if _est_premier(valeur):
        return f"{valeur} est un nombre premier."
    diviseur = _plus_petit_diviseur(valeur) if valeur > 3 else None
    detail = f" (divisible par {diviseur})" if diviseur else ""
    return f"{valeur} n'est PAS un nombre premier{detail}."


# --------------------------------------------------------------- fichiers
def _nom_fichier(url: str, reponse) -> str:
    nom = ""
    cd = reponse.headers.get("Content-Disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
    if m:
        nom = unquote(m.group(1))
    if not nom:
        nom = Path(unquote(urlparse(url).path)).name
    nom = re.sub(r"[^\w.\-]", "_", nom) or "fichier"
    if "." not in nom:
        ext = mimetypes.guess_extension(reponse.headers.get("Content-Type", "").split(";")[0].strip())
        nom += ext or ""
    return nom


def _url_publique(url: str) -> bool:
    """Refuse localhost / réseaux privés / métadonnées cloud (protection SSRF basique)."""
    hote = urlparse(url).hostname
    if not hote:
        return False
    try:
        for info in socket.getaddrinfo(hote, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
    except socket.gaierror:
        return False
    return True


def _nom_libre(nom: str) -> Path:
    """Évite d'écraser un fichier existant : nom.pdf -> nom_1.pdf ..."""
    chemin = DOSSIER / nom
    i = 1
    while chemin.exists():
        chemin = DOSSIER / f"{Path(nom).stem}_{i}{Path(nom).suffix}"
        i += 1
    return chemin


@tool
def telecharger_fichier(url: str) -> str:
    """Télécharge un fichier depuis une URL http(s) et renvoie son chemin local. Lis-le ensuite avec lire_fichier."""
    if not url.startswith(("http://", "https://")):
        return "Erreur : l'URL doit commencer par http:// ou https://"
    if os.getenv("ALLOW_LOCAL_URLS") != "1" and not _url_publique(url):
        return "Erreur : URL refusée (adresse locale ou privée)."
    chemin = None
    try:
        with requests.get(url, stream=True, timeout=30, headers={"User-Agent": "Mozilla/5.0"}) as r:
            r.raise_for_status()
            chemin = _nom_libre(_nom_fichier(url, r))
            taille = 0
            with open(chemin, "wb") as f:
                for bloc in r.iter_content(65536):
                    taille += len(bloc)
                    if taille > MAX_TELECHARGEMENT:
                        raise ValueError("fichier trop gros (> 50 Mo)")
                    f.write(bloc)
    except Exception as e:
        if chemin and chemin.exists():
            chemin.unlink()
        return f"Erreur de téléchargement : {e}"
    return f"Fichier enregistré : {chemin.name} ({taille} octets). Lis-le avec lire_fichier(chemin='{chemin.name}')."


def _chemin_autorise(chemin: str) -> Path:
    """Lecture limitée au dossier des téléchargements (le .env du projet reste inaccessible)."""
    p = (DOSSIER / chemin).resolve()  # un chemin absolu remplace DOSSIER, d'où la vérification ci-dessous
    if DOSSIER not in p.parents:
        raise PermissionError("lecture autorisée uniquement dans le dossier des téléchargements")
    if not p.is_file():
        raise FileNotFoundError(f"fichier introuvable : {p.name}")
    return p


_CACHE_PDF: dict[tuple, str] = {}


def _lire_pdf(p: Path) -> str:
    cle = (str(p), p.stat().st_mtime)
    if cle not in _CACHE_PDF:
        from pypdf import PdfReader

        pages = [f"--- page {i} ---\n{page.extract_text() or ''}"
                 for i, page in enumerate(PdfReader(str(p)).pages, start=1)]
        _CACHE_PDF[cle] = "\n".join(pages)
    return _CACHE_PDF[cle]


@tool
def lire_fichier(chemin: str, debut: int = 0, longueur: int = TAILLE_TRANCHE) -> str:
    """Lit un fichier texte (txt, md, csv, json, code...) ou PDF du dossier de téléchargements, par morceaux. 'debut' = position en caractères, 'longueur' = taille du morceau."""
    try:
        p = _chemin_autorise(chemin)
        if p.suffix.lower() == ".pdf":
            contenu = _lire_pdf(p)
            if not re.sub(r"--- page \d+ ---|\s", "", contenu):
                return "PDF sans texte extractible (probablement un scan : OCR non disponible)."
        else:
            contenu = p.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"Erreur de lecture : {e}"
    # tronquer (et non nettoyer) : on garde l'indentation et la structure des fichiers
    return tronquer(_tranche(contenu, debut, longueur, p.name), 8000)


# ------------------------------------------------------------------ YouTube
_CACHE_TRANSCRIPTIONS: dict[str, str] = {}


def _id_video(url_ou_id: str) -> str | None:
    m = re.search(r"(?:v=|youtu\.be/|embed/|shorts/|live/)([\w-]{11})", url_ou_id)
    if m:
        return m.group(1)
    return url_ou_id.strip() if re.fullmatch(r"[\w-]{11}", url_ou_id.strip()) else None


def _recuperer_transcription(video_id: str) -> str:
    from youtube_transcript_api import YouTubeTranscriptApi

    langues = ["fr", "en"]
    try:  # versions récentes
        segments = YouTubeTranscriptApi().fetch(video_id, languages=langues)
        return " ".join(s.text for s in segments)
    except AttributeError:  # anciennes versions
        segments = YouTubeTranscriptApi.get_transcript(video_id, languages=langues)
        return " ".join(s["text"] for s in segments)


@tool
def transcription_youtube(url: str, debut: int = 0, longueur: int = TAILLE_TRANCHE) -> str:
    """Lit la transcription (sous-titres) d'une vidéo YouTube à partir de son URL, par morceaux. 'debut' = position en caractères, 'longueur' = taille du morceau."""
    video_id = _id_video(url)
    if not video_id:
        return "Erreur : impossible de trouver l'identifiant de la vidéo dans cette URL."
    try:
        if video_id not in _CACHE_TRANSCRIPTIONS:
            _CACHE_TRANSCRIPTIONS[video_id] = _recuperer_transcription(video_id)
    except Exception as e:
        return f"Erreur : transcription indisponible ({type(e).__name__}: {str(e)[:200]})"
    return tronquer(_tranche(_CACHE_TRANSCRIPTIONS[video_id], debut, longueur, f"vidéo {video_id}"), 8000)


# ---------------------------------------------------------------------- SQL
_INTERDITS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|truncate|grant|revoke|vacuum|copy|call|exec|into)\b",
    re.I,
)
MAX_LIGNES = 50
_ENGINES: dict = {}


def _verifier_lecture_seule(requete: str) -> str:
    q = requete.strip().rstrip(";").strip()
    # on ignore commentaires et littéraux : WHERE nom = 'update' reste autorisé
    nu = re.sub(r"--[^\n]*|/\*.*?\*/", " ", q, flags=re.S)
    nu = re.sub(r"'(?:[^']|'')*'", "''", nu)
    nu = re.sub(r'"(?:[^"]|"")*"', '""', nu)
    if ";" in nu:
        raise ValueError("une seule requête à la fois")
    if not re.match(r"(?is)^\s*(select|with)\b", nu):
        raise ValueError("seules les requêtes SELECT (ou WITH ... SELECT) sont autorisées")
    if _INTERDITS.search(nu):
        raise ValueError("mot-clé interdit : requête en lecture seule uniquement")
    return q



def _moteur(url_connexion: str = ""):
    """Engine SQL mis en cache. Utilise le .env si aucune URL valide n'est fournie."""

    from sqlalchemy import create_engine, event

    # Ignore les valeurs invalides comme N/A
    url = (url_connexion or "").strip()

    if not url.startswith(("postgresql://", "postgres://", "sqlite://")):
        url = os.getenv("EXAM_DB_URL", "").strip()

    if not url:
        raise ValueError(
            "EXAM_DB_URL absent ou vide dans le fichier .env"
        )

    # Corrige l'ancien préfixe PostgreSQL
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]

    # Réutilise le moteur s'il existe déjà
    if url not in _ENGINES:
        engine = create_engine(
            url,
            pool_pre_ping=True,
            connect_args={"connect_timeout": 10}
            if url.startswith("postgresql://") else {}
        )

        if engine.dialect.name == "sqlite":
            @event.listens_for(engine, "connect")
            def _lecture_seule(dbapi_con, _):
                dbapi_con.execute("PRAGMA query_only = ON")

        _ENGINES[url] = engine

    return _ENGINES[url]



@tool
def sql_decrire_base(url_connexion: str = "") -> str:
    """Liste les colonnes (et 3 lignes d'exemple) des tables equipes et joueurs. À appeler EN PREMIER pour toute question SQL."""

    try:
        from sqlalchemy import inspect

        print("[SQL] Connexion...", flush=True)
        moteur = _moteur(url_connexion)

        insp = inspect(moteur)

        # Uniquement les deux tables utiles à l'examen
        tables_disponibles = insp.get_table_names()
        tables = [
            t for t in ("equipes", "joueurs")
            if t in tables_disponibles
        ]

        if not tables:
            return "Erreur : tables equipes et joueurs introuvables."

        lignes = []

        for t in tables:
            colonnes = insp.get_columns(t)

            cols = ", ".join(
                f"{c['name']} ({c['type']})"
                for c in colonnes
            )

            lignes.append(f"{t}: {cols}")

            # 3 lignes d'exemple : montre le sens des colonnes (ville, stade, nom...)
            try:
                from sqlalchemy import text

                with moteur.connect() as conn:
                    res = conn.execute(text(f"SELECT * FROM {t} LIMIT 3"))
                    lignes.append("  exemples :")
                    for ligne in res.fetchall():
                        lignes.append("  " + " | ".join(str(v) for v in ligne))
            except Exception as e:
                lignes.append(f"  (exemples indisponibles : {e})")

        print("[SQL] Description terminée.", flush=True)

        return nettoyer_sortie("\n".join(lignes))

    except Exception as e:
        print("[SQL ERREUR]", repr(e), flush=True)
        return f"Erreur SQL : {e}"




@tool
def sql_requete(requete: str, url_connexion: str = "") -> str:
    """Exécute une requête SQL en lecture seule et renvoie jusqu'à 50 lignes."""

    try:
        from sqlalchemy import text

        q = _verifier_lecture_seule(requete)

        with _moteur(url_connexion).connect() as conn:
            res = conn.execute(text(q))
            colonnes = list(res.keys())
            lignes = res.fetchmany(MAX_LIGNES + 1)

    except Exception as e:
        return f"Erreur SQL : {e}"

    plus = len(lignes) > MAX_LIGNES

    corps = "\n".join(
        " | ".join(str(v) for v in ligne)
        for ligne in lignes[:MAX_LIGNES]
    )

    suffixe = (
        f"\n[Limité à {MAX_LIGNES} lignes]"
        if plus else ""
    )

    return nettoyer_sortie(
        " | ".join(colonnes) + "\n" +
        (corps or "(aucune ligne)") + suffixe
    )



# ------------------------------------------------------------- historique
@tool
def historique_conversation() -> str:
    """Renvoie toutes les questions déjà posées pendant cet examen (numéro, énoncé exact, consigne, réponse envoyée), triées par numéro. À utiliser pour toute question qui porte sur les questions ou réponses précédentes."""
    return nettoyer_sortie(memoire.resume())


@tool
def laisser_humain_repondre(raison: str = "") -> str:
    """À appeler UNIQUEMENT si la question demande explicitement que l'utilisateur (l'humain) réponde lui-même, ou exige une information personnelle que tu ne peux pas connaître. Le programme s'arrête alors et l'humain saisit la réponse finale. 'raison' = pourquoi tu passes la main."""
    return "Un humain va répondre à ta place."  # jamais exécuté : le graphe intercepte cet appel


def extraire_albums_studio(wikitexte: str) -> str:
    """Transforme le tableau Studio albums de Wikipédia en texte lisible."""

    section = re.search(
        r"^===\s*Studio albums\s*===(.*?)(?=^={2,}.*?={2,}\s*$|\Z)",
        wikitexte,
        re.I | re.M | re.S
    )

    if not section:
        return "Section Studio albums introuvable."

    tableau = section.group(1)

    lignes = re.findall(
        r"\|-\s*\n\s*\|(\d{4})\s*\n\s*\|([^\n]+)",
        tableau
    )

    if not lignes:
        return "Aucun album studio extrait du tableau."

    resultat = ["LISTE DES STUDIO ALBUMS :"]

    for annee, album in lignes:
        # Nettoyage des liens Wikipédia
        album = re.sub(
            r"\[\[([^|\]]+)\|([^\]]+)\]\]",
            r"\2",
            album
        )
        album = re.sub(r"\[\[([^\]]+)\]\]", r"\1", album)

        # Suppression des balises HTML
        album = re.sub(r"<[^>]+>", "", album)

        resultat.append(f"- Année : {annee} | Album : {album.strip()}")

    return "\n".join(resultat)


@tool
def compter_albums_wikipedia(
    titre: str,
    annee_debut: int,
    annee_fin: int
) -> str:
    """Compte les albums studio d'un artiste entre deux années incluses,
    en utilisant la version 2022 de Wikipédia."""

    resultat = wikipedia.invoke({
        "titre": titre,
        "annee": 2022,
        "section": "Discography"
    })

    annees = re.findall(
        r"- Année : (\d{4}) \| Album :",
        resultat
    )

    compteur = sum(
        1 for annee in annees
        if annee_debut <= int(annee) <= annee_fin
    )

    return str(compteur)




@tool
def wikipedia(titre: str, annee: int = 0, section: str = "", debut: int = 0) -> str:
    """
    Consulte une page de Wikipédia anglais.

    PARAMÈTRES :
    - titre : titre exact de la page.
    - annee : version historique à la fin de l'année demandée.
    - section : section à consulter, par exemple 'Discography'.
    - debut : position à partir de laquelle continuer la lecture.

    IMPORTANT :
    1. Pour une question sur la discographie, utilise section='Discography'.
    2. La réponse est paginée par morceaux de 6000 caractères.
    3. Si le résultat indique 'Pour la suite, rappelle l'outil avec debut=6000',
       tu dois rappeler CET outil wikipedia avec les mêmes titre, annee et section,
       et debut=6000.
    4. Pour chaque nouveau morceau, augmente debut de 6000.
    5. Continue jusqu'à obtenir la mention '(fin du document)'.
    6. N'utilise JAMAIS lire_fichier pour lire le résultat de cet outil.
       Le contenu est déjà directement accessible dans la réponse.
    7. Ne considère jamais une lecture partielle comme une lecture complète.
    8. Ne réponds pas avant d'avoir trouvé les informations nécessaires.
    """
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "redirects": 1,
        "titles": titre,
        "prop": "revisions",
        "rvprop": "content",
        "rvslots": "main",
        "rvlimit": 1,
    }

    if annee:
        params.update({
            "rvstart": f"{annee}-12-31T23:59:59Z",
            "rvdir": "older",
        })

    try:
        r = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params=params,
            timeout=30,
            headers={"User-Agent": "AgentExamen/1.0"}
        )
        r.raise_for_status()
        data = r.json()

        pages = data.get("query", {}).get("pages", [])

        if not pages or "missing" in pages[0]:
            return f"Erreur Wikipédia : page introuvable : {titre}"

        page = pages[0]
        revisions = page.get("revisions", [])

        if not revisions:
            return f"Erreur Wikipédia : aucune révision disponible pour {annee}."

        contenu = revisions[0]["slots"]["main"]["content"]

    except Exception as e:
        return f"Erreur Wikipédia : {type(e).__name__}: {e}"

    if section:
        m = re.search(
            rf"^(=+)[^\n=]*{re.escape(section)}[^\n=]*\1\s*$",
            contenu,
            re.I | re.M
        )

        if not m:
            return f"Section '{section}' introuvable."

        niveau = len(m.group(1))
        fin = re.search(
            rf"^={{1,{niveau}}}[^=\n].*$",
            contenu[m.end():],
            re.M
        )

        contenu = (
            contenu[m.start():m.end() + fin.start()]
            if fin else contenu[m.start():]
        )

        if section.lower() == "discography":
            resume = extraire_albums_studio(contenu)
            contenu = resume + "\n\n" + contenu

    return _tranche(
        contenu,
        debut,
        6000,
        f"wikipedia {page['title']} {annee or 'actuelle'}"
    )

    



TOOLS = [
    laisser_humain_repondre,
    historique_conversation,
    recherche_web,
    calculatrice,
    est_premier,
    telecharger_fichier,
    lire_fichier,
    transcription_youtube,
    sql_decrire_base,
    sql_requete,
    wikipedia,
    compter_albums_wikipedia
]