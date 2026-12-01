from pydantic import BaseModel


def text_creator(obj: BaseModel) -> str:

    arguments = "\n".join(
        f"""
        - Name: {arg.name}
          Type: {arg.type}
          Required: {arg.required}
          Description: {arg.description}
        """
        for arg in obj.arguments
    )

    return f"""
    Function: {obj.function}
    Tool: {getattr(obj, 'tool', 'unknown')}

    Description: {obj.description}

    Use Cases:
    {' '.join(obj.use_when)}

    Arguments:
    {arguments or 'None'}

    Returns: {obj.returns}

    Examples:
    {' '.join(obj.examples)}

    Safety:
    {' '.join(obj.safety) if obj.safety else 'None'}
    """.strip()
