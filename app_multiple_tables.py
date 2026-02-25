# import base modules
import uuid
import sys
import os
import ast
from flask import Flask, render_template, request, jsonify, session

# Add the parent directory to sys.path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from helper_functions_gpt import chatgpt_chat
from helper_functions_sql import get_mysql_table_schema, reformat_json_response, execute_query
from helper_functions_prompt import decide_tables, sql_prompt_generator, db_n_table_decider

app = Flask(__name__)
app.secret_key = os.environ.get("flask_key")  # Required for session management


db_config = {
    "host": os.environ.get("DB_HOST"),
    "user": os.environ.get("DB_USERNAME"),
    "password": os.environ.get("DB_PSD"),
    "database": os.environ.get("DB_NAME")
}


@app.route("/", methods=['POST', 'GET'])
def query_view():
    """
    function for interacting with chatbot
    """
    print(session)
    if 'session_id' not in session:
        session['session_id'] = str(uuid.uuid4())  # Assign a unique session ID

    if 'chat_history' not in session:
        session['chat_history'] = []  # Initialize chat history for the session
        session['sql_latest_5_history'],session['rag_latest_5_history'] = list(),list()

    if request.method == 'POST':
        session['sql_latest_5_history'] = session['sql_latest_5_history'][-5:]
        user_query = request.form['prompt']

        # Get response from GPT
        tables_decider = decide_tables(user_query=user_query)
        llm1_response = chatgpt_chat(messages=[{"role": "user","content": tables_decider}],model="gpt-4o")            
        tables = ast.literal_eval(llm1_response)   # convert string of list into list
        
        print(tables," >>>>>>>>>>>>>> selected tables")

        if len(session['sql_latest_5_history'])==0:
            sql_schema_for_tables = get_mysql_table_schema(db_config=db_config, tables=tables)
            sql_prompt = sql_prompt_generator(user_query=user_query, sql_schema_for_tables=sql_schema_for_tables)
            sql_query_dict = chatgpt_chat(messages=[{"role": "user", "content": sql_prompt}],model="gpt-4o")
            sql_query = reformat_json_response(sql_query_dict)['sql_query']
            sql_result = execute_query(db_config, sql_query)
        else:
            system_message =  (
                "You are an SQL-focused AI assistant that generates context-aware SQL queries. "
                "Your task is to analyze the user's current query alongside chat history, "
                "which includes prior SQL queries/results and user messages. "
                "When the user refers to past results (e.g., 'his age' or 'those orders'), "
                "identify the exact entity/condition from chat history and use it to reconstruct a complete SQL query."
            )
            formatted_history = []
            for sql_messages in session['sql_latest_5_history']:
                for messgae in sql_messages:
                    for key, value in messgae.items():
                        formatted_history.append(f"{key}:{value}")

            formatted_history = "\n".join(formatted_history)

            sql_schema_for_tables = get_mysql_table_schema(db_config=db_config, tables=tables)
            sql_prompt = sql_prompt_generator(user_query=user_query, sql_schema_for_tables=sql_schema_for_tables)            
            llm2_prompt = (
            f"Role: {system_message}\n"
            " Instructions\n"
            "1. Contextual Analysis: Review chat history to identify entities, values, and relevant context for the current query.\n"
            "2. Reference Resolution: Resolve ambiguous references (e.g., 'them', 'that department') by linking them back to specific entities from previous interactions. If the user asks a follow-up question using phrases like 'now show me', 'their','them', 'his', 'those','the department', or 'it', resolve the reference by tracing back to previous queries and results. Always preserve the context and structure of the conversation.\n"
            "3. Query Reconstruction: Reformulate the user's query into a fully qualified SQL statement, ensuring clarity and accuracy by incorporating relevant historical context.\n"
            
            " Chat History (Use for Context)\n"
            f"{formatted_history}\n\n"

            " Current User Query along with SQL database schema\n"
            f"schema: {sql_prompt}\n\n"
            f"Query: {user_query}\n"

            "Note"
            "If 'it' is mentioned in the query and context is present then understand the context and generate query likewise"
            "Output Format\n"
            "Return **ONLY** a JSON object with these details:\n\n"
            "{\n"
                "'sql_query': 'your_generated_query',\n"
                "'context_used': ['entity_from_history_1', 'entity_from_history_2']\n"
            "}\n\n"
            "Example User Interaction\n"
            "User: How many people are in the sales department?\n"
            "Assistant: There are 217 people in the sales department.\n"
            "SQL query for the result was:"
            "{'sql_query': 'SELECT COUNT(*) FROM employees WHERE LOWER(department) = \"sales\";'}\n\n")

            sql_query_dict = chatgpt_chat(messages=[{"role": "user", "content": llm2_prompt}],model="gpt-4o")
            sql_query = reformat_json_response(sql_query_dict)['sql_query']
            sql_result = execute_query(db_config, sql_query)

        if sql_result:
        # Prepare llm3 prompt with SQL execution result
            llm3_prompt = (
                    "You are a responder LLM. \n\n"
                    "Based on the user's query and the SQL query execution result below, provide a natural language answer that is informative and references the SQL result when needed.\n\n"
                    "If query response has salary, mention salary in INR not in dollar."
                    "Answer shortly \n\n"
                    "User Query: " + user_query + "\n\n"
                    "Result: " + str(sql_result))

            llm3_response = chatgpt_chat(messages=[{"role": "user","content": llm3_prompt}],model="gpt-3.5-turbo")
            
            response = llm3_response + "\n\n" +f"SQL query for the result was: \n{sql_query_dict}."
            session['sql_latest_5_history'].append([{"role":"user", "message":user_query},{"role": "assistant", "message": response}])
            session['sql_latest_5_history'] = list(session['sql_latest_5_history']) 

        # Append user input and bot response to session history
        session['chat_history'].append({"role": "user", "content": user_query})
        session['chat_history'].append({"role": "assistant", "content": response}) 
        session.modified = True                                         # Ensure session updates are saved
        return jsonify({'response': response, 'history': session['chat_history']})
    return render_template('chat.html', chat_history=session['chat_history'])


@app.route('/logout', methods=['POST'])
def logout():
    session.clear()  
    return '', 204  


if __name__ == "__main__":
    app.run(debug=True)