from enum import Enum


class LLMModel(str, Enum):
    """Azure OpenAI model deployments used across agents.

    Keep this to models that still have a live Azure deployment. What a value does
    depends on the API the agent uses:
    - Chat Completions (AzureOpenAI: HeX, VAX): the value is a label, not a selector.
      AZURE_OPENAI_ENDPOINT carries the full deployment path
      (.../deployments/<name>/chat/completions), so the env var picks the model.
    - Responses API (AzureOpenAIResponses: SSC): the value is the deployment name and
      does pick the model; AZURE_OPENAI_ENDPOINT is the account's base URL.
    Either way a stale entry fails at request time — a retired model returns 410 Gone,
    a missing deployment 404 — rather than at import, so tests and startup miss it.
    """

    GPT_4_1 = "gpt-4.1"
    GPT_5_MINI = "gpt-5-mini-nex"
    GPT_6_1_SOL = "gpt-6.1-sol"


VAX_STUDY_GPT_MODEL: str = LLMModel.GPT_4_1
