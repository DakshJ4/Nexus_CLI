import json
from pathlib import Path
from os import path
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent

class JsonLoader[T: BaseModel]:

    def __init__(
        self,
        model: type[T],
        file_path: str,
        data_key: str = "tools"
    ):
        self.model = model
        self.file_path = Path(path.join(ROOT_DIR,"documents", file_path))
        self.data_key = data_key

    def load(self) -> list[T]:
        with self.file_path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError("JSON file must contain an object")

        items = data.get(self.data_key)

        if not isinstance(items, list):
            raise ValueError(
                f"JSON file must contain a '{self.data_key}' array"
            )

        return [
            self.model.model_validate(item)
            for item in items
        ]