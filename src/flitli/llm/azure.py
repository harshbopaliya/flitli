"""Azure OpenAI and Azure AI Foundry deployments, through Azure's OpenAI v1
endpoint. The model in the spec is the deployment name: azure:my-deployment.
Set FLITLI_AZURE_BASE_URL=https://NAME.openai.azure.com/openai/v1"""

from __future__ import annotations

from .openai_chat import OpenAIChat


class Azure(OpenAIChat):
    def headers(self) -> dict[str, str]:
        return {"content-type": "application/json", "api-key": self.require_key("AZURE_OPENAI_API_KEY")}
