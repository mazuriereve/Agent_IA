import os
import config  # noqa: F401  (charge le .env)
from langchain.chat_models import init_chat_model

from tools import TOOLS

# MODEL_NAME dans le .env, sinon Ollama par défaut
model_name = os.getenv("MODEL_NAME", "ollama:gemma4:e4b")
print(f"Modèle chargé : {model_name}")

llm = init_chat_model(model=model_name)
llm_with_tools = llm.bind_tools(TOOLS)
