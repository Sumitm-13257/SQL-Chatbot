from flask import Flask, render_template, request, jsonify, session
import openai
import uuid
import sys
import os
import json
from os.path import join, dirname
from dotenv import load_dotenv
load_dotenv(dotenv_path=".env") 


# OpenAI API Key OPENAI_API_KEY
client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))


# Function to interact with OpenAI API
def chatgpt_chat(messages, model="gpt-3.5-turbo"):
    response = client.chat.completions.create(
        model=model,
        messages=messages
    )
    return response.choices[0].message.content



def reformat_json_response(llm_response):
    """
    Clean JSON responses from LLM with safe defaults
    Args:
        llm_response: Raw LLM response string
    Returns:
        dict: Parsed JSON or empty dict if parsing fails
    """
    # Handle empty/None input immediately
    if not llm_response:
        print("Warning: Empty input received")
        return {}

    try:
        # Clean JSON-markdown formatting if present
        if llm_response.startswith("```json"):
            cleaned = llm_response.strip("`").replace("json\n", "", 1).strip()
            print("Cleaned JSON:", cleaned)
            return json.loads(cleaned)
        
        # Handle regular JSON
        return json.loads(llm_response)
        
    except json.JSONDecodeError as e:
        print(f"JSON Parse Error: {e}\nOriginal Response: {llm_response}")
    except Exception as e:
        print(f"Unexpected error: {e}")
    
    return {}  # Explicit safe default
        








# ---------------------------------------------------------


## Existing Code -
# def reformat_json_response(llm_response):
#     """
#     if the response has format like this
#     ```json{ "flag": 1 }``` 
#     then remove trailing character from it and send dictionary only
#     """
#     try:   
        
#         if llm_response.startswith("```json"):
#             cleaned_response = llm_response.strip("`").replace("json\n", "", 1).strip()
#             print("cleaned response ", cleaned_response)
#             llm_json = json.loads(cleaned_response)
#         else:
#             llm_json = json.loads(llm_response)
#         return llm_json
#     except Exception as e:
#         print("Exception occurred while parsing JSON:", e)