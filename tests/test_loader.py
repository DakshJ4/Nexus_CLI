from utils.json_loader import JsonLoader
from models.os import OsTool

os_tools = JsonLoader(
    model=OsTool,
    file_path= "os.json"
).load()


print(f"Loaded {len(os_tools)} OS tools:")
for obj in os_tools:
    for key, value in obj:
        print(key, value)
    print("\n\n")