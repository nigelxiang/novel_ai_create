import json
import yaml
import os

class PromptRegistry:
    def __init__(self, prompt_dir="prompts"):
        self.prompt_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), prompt_dir)
        self._prompts = {}
        self._load_prompts()

    def _load_prompts(self):
        yaml_path = os.path.join(self.prompt_dir, "prompts.yaml")
        if os.path.exists(yaml_path):
            with open(yaml_path, 'r', encoding='utf-8') as f:
                self._prompts = yaml.safe_load(f) or {}

    def get_prompt(self, key: str, **kwargs) -> str:
        template = self._prompts.get(key, "")
        if kwargs:
            try:
                return template.format(**kwargs)
            except KeyError as e:
                # If there are missing keys in format, ignore them (or handle properly)
                pass
        return template

