import os

from openai import OpenAI


client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
response = client.models.list()

for model in response.data:
    print(model.id)
