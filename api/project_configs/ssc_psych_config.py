from typing import List

from agno.agent import Agent

from agents.ssc_psych_agent import get_ssc_psych_agent
from api.project_configs.project_config import ProjectConfig, ProjectName


class SscPsychConfig(ProjectConfig):
    """Configuration for the SSC Psychologie project."""

    @property
    def project_name(self) -> str:
        return ProjectName.SSC_PSYCH.value

    @property
    def cors_origins(self) -> List[str]:
        return ["https://ssc-psych-chatbot-ui.politesmoke-3283667d.swedencentral.azurecontainerapps.io"]

    def get_agents(self) -> List[Agent]:
        """Initialize SSC Psychologie agent."""
        return [get_ssc_psych_agent()]

    async def load_knowledge(self, agents: List[Agent]) -> None:
        """Nothing to load: the ``ssc-psych-knowledge-sync`` job keeps the knowledge base current (#51).

        Loading here crawled the whole site on every replica start (about 140 s), kept old versions
        of changed pages searchable next to the new ones, and never removed a page the SSC deleted.
        scripts/sync_ssc_psych_knowledge.py replaces what changed and deletes what is gone.
        """
        return None
