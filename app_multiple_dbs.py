# import base modules
import uuid
import sys
import os
from flask import Flask, render_template, request, jsonify, session, send_file, make_response
from dotenv import load_dotenv
load_dotenv(dotenv_path=".env") 
import pandas as pd
from io import BytesIO, StringIO
from uuid import uuid4
import re
import sqlparse



# Add the parent directory to sys.path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from helper_functions_gpt import chatgpt_chat, reformat_json_response
from helper_functions_sql import execute_query, get_mysql_db_table_schema, get_available_years, handle_initial_response, generate_file_buffers
from helper_functions_prompt import sql_prompt_generator, db_n_table_decider ,normalize_symbols

buffer_store = {}  # Global in-memory store for CSV/Excel buffers

app = Flask(__name__)
app.secret_key = os.environ.get("flask_key")  # Required for session management


db_config = {
    "host": os.environ.get("DB_HOST"),
    "user": os.environ.get("DB_USERNAME"),
    "password": os.environ.get("DB_PSD"),
}



@app.route("/", methods=['POST', 'GET'])
def query_view():
    """
    function for interacting with chatbot
    """
    tab_id = request.args.get('tab_id') or request.form.get('tab_id') or request.headers.get('Tab-Id')

    # Allow initial page render without tab_id
    if not tab_id and request.method == 'GET' and request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return render_template('chat.html', chat_history=[])

    if not tab_id:
        return "Missing tab_id", 400

    # Initialize tab_sessions container in global session
    if 'tab_sessions' not in session:
        session['tab_sessions'] = {}

    # If new tab_id, initialize its session state
    if tab_id not in session['tab_sessions']:
        session['tab_sessions'][tab_id] = {
            'session_id': str(uuid.uuid4()),
            'available_years': get_available_years(db_config),
            'chat_history': [],
            'sql_latest_5_history': []
        }

    # Use local reference to avoid repetition
    tab_session = session['tab_sessions'][tab_id]

    # If AJAX GET (load chat history)
    if request.method == 'GET' and request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'history': tab_session['chat_history']})

    if request.method == 'POST':
        tab_session['sql_latest_5_history'] = tab_session['sql_latest_5_history'][-5:]

        user_query = request.form['prompt']
        user_query = normalize_symbols(user_query)


        # Handle initial keyword-based response
        is_response, result = handle_initial_response(user_query, db_config, tab_session)
        session.modified = True

        if is_response:
            return result  # Predefined Flask response (e.g. FAQ match)

        user_query = result  # Normalized query from handler
        tables_decider_response = db_n_table_decider(user_query)
        tables_decider = tables_decider_response if isinstance(tables_decider_response, str) else str(tables_decider_response)
        llm1_response = chatgpt_chat(messages=[{"role": "user", "content": tables_decider}], model="gpt-4o")
        db_with_tables = reformat_json_response(llm1_response)

        if len(tab_session['sql_latest_5_history']) == 0:
            sql_schema_for_tables = get_mysql_db_table_schema(db_config=db_config, db_with_tables=db_with_tables)
            sql_prompt = sql_prompt_generator(user_query=user_query, sql_schema_for_tables=sql_schema_for_tables)
            sql_query_dict = chatgpt_chat(messages=[{"role": "user", "content": sql_prompt}], model="gpt-4o")
            sql_query = reformat_json_response(sql_query_dict)['sql_query']

            if sql_query.strip().upper() == "INVALID":
                response = "⚠️ Please provide a valid database-related query."
                tab_session['chat_history'].append({"role": "user", "content": user_query})
                tab_session['chat_history'].append({"role": "assistant", "content": response})
                session.modified = True
                return jsonify({'response': response, 'history': tab_session['chat_history']})
            
            sql_result = execute_query(db_config, sql_query)
            
        else:
            system_message = (
                "You are an SQL-focused AI assistant that generates context-aware SQL queries. "
                "Your task is to analyze the user's current query alongside chat history, "
                "which includes prior SQL queries/results and user messages. "
                "When the user refers to past results (e.g., 'his age' or 'those orders'), "
                "identify the exact entity/condition from chat history and use it to reconstruct a complete SQL query."
            )

            formatted_history = []
            for sql_messages in tab_session['sql_latest_5_history']:
                for message in sql_messages:
                    for key, value in message.items():
                        formatted_history.append(f"{key}:{value}")
            formatted_history = "\n".join(formatted_history)

            sql_schema_for_tables = get_mysql_db_table_schema(db_config=db_config, db_with_tables=db_with_tables)
            sql_prompt = sql_prompt_generator(user_query=user_query, sql_schema_for_tables=sql_schema_for_tables)

            llm2_prompt = (
                f"Role: {system_message}\n"
                " Instructions\n"
                "1. Contextual Analysis: Review chat history to identify entities, values, and relevant context for the current query.\n"
                "2. Reference Resolution: Resolve ambiguous references (e.g., 'them', 'that department') by linking them back to specific entities from previous interactions. "
                "If the user asks a follow-up question using phrases like 'now show me', 'their','them', 'his', 'those','the department', or 'it', resolve the reference by tracing back to previous queries and results. "
                "Always preserve the context and structure of the conversation.\n"
                "3. Query Reconstruction: Reformulate the user's query into a fully qualified SQL statement, ensuring clarity and accuracy by incorporating relevant historical context.\n\n"
                " Chat History (Use for Context)\n"
                f"{formatted_history}\n\n"
                " Current User Query along with SQL database schema\n"
                f"schema: {sql_prompt}\n\n"
                f"Query: {user_query}\n"
                "Note: If 'it' is mentioned in the query and context is present then understand the context and generate query likewise.\n"
                "Output Format:\n"
                "{\n"
                "'sql_query': 'your_generated_query',\n"
                "'context_used': ['entity_from_history_1', 'entity_from_history_2']\n"
                "}"
            )

            sql_query_dict = chatgpt_chat(messages=[{"role": "user", "content": llm2_prompt}], model="gpt-4o")
            sql_query = reformat_json_response(sql_query_dict)['sql_query']

            if sql_query.strip().upper() == "INVALID":
                response = "⚠️ Please provide a valid database-related query."
                tab_session['chat_history'].append({"role": "user", "content": user_query})
                tab_session['chat_history'].append({"role": "assistant", "content": response})
                session.modified = True
                return jsonify({'response': response, 'history': tab_session['chat_history']})

            sql_result = execute_query(db_config, sql_query)

        if sql_result:
            result_to_display = sql_result[:5] if len(sql_result) > 5 else sql_result
            llm3_prompt = (
                "You are a responder LLM. \n\n"
                "Based on the user's query and the SQL query execution result below, provide a natural language answer that is informative and references the SQL result when needed.\n\n"
                "If query response has salary, mention salary in INR not in dollar.\n"
                "Answer shortly.\n\n"
                f"User Query: {user_query}\n\n"
                f"Result: {result_to_display}"
            )
            llm3_response = chatgpt_chat(messages=[{"role": "user", "content": llm3_prompt}], model="gpt-4o")
            pretty_sql = sqlparse.format(sql_query, reindent=True, keyword_case='upper')
            formatted_sql_html = f"<pre><code>{pretty_sql}</code></pre>"

            if len(sql_result) > 5:
                buffer_id = str(uuid.uuid4())
                csv_buffer, excel_buffer = generate_file_buffers(sql_result)
                buffer_store[buffer_id] = {
                    "csv": csv_buffer.getvalue(),
                    "excel": excel_buffer.getvalue()
                }

                preview_links = f"""
                <br>
                <div style="padding: 15px; background-color: #f8f9fa; border-radius: 10px; box-shadow: 0 0 10px rgba(0,0,0,0.05);">
                    <p>📄 Too many rows to display here:</p>
                    <a href='/preview_csv?buffer_id={buffer_id}' target="_blank" class='btn btn-primary btn-sm'>🔍 Preview Results</a><br>
                    <a href='/download_csv?buffer_id={buffer_id}' target='_blank' class='btn btn-success btn-sm'>⬇️ Download CSV</a><br>
                    <a href='/download_excel?buffer_id={buffer_id}' target='_blank' class='btn btn-success btn-sm'>⬇️ Download Excel</a><br>
                </div>
                """
                response = llm3_response + preview_links + "<br><br><strong>SQL Query:</strong>" + formatted_sql_html
            else:
                response = llm3_response + "<br><br><strong>SQL Query:</strong>" + formatted_sql_html

            tab_session['sql_latest_5_history'].append([
                {"role": "user", "message": user_query},
                {"role": "assistant", "message": response}
            ])
        else:
            response = "I couldn't retrieve any results for your query. Please try rephrasing."

        # Append messages to tab-specific chat history
        tab_session['chat_history'].append({"role": "user", "content": user_query})
        tab_session['chat_history'].append({"role": "assistant", "content": response})

        # Save updated session for this tab
        session['tab_sessions'][tab_id] = tab_session
        session.modified = True

        return jsonify({'response': response, 'history': tab_session['chat_history']})

    # Final render (on full page load)
    return render_template('chat.html', chat_history=[])





@app.route("/preview_csv")
def preview_csv():
    buffer_id = request.args.get("buffer_id")
    if not buffer_id or buffer_id not in buffer_store:
        return "CSV preview not available", 404

    csv_str = buffer_store[buffer_id]["csv"]
    df = pd.read_csv(StringIO(csv_str))
    table_html = df.head(20).to_html(classes="table table-bordered table-hover table-striped", index=False)

    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>CSV Preview</title>
        <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
        <style>
            body {{
                padding: 30px;
                background-color: #f8f9fa;
            }}
            .table-container {{
                overflow-x: auto;
                background-color: white;
                padding: 20px;
                border-radius: 10px;
                box-shadow: 0 0 15px rgba(0,0,0,0.05);
            }}
        </style>
    </head>
    <body>
        <div>
            <a href='/download_csv?buffer_id={buffer_id}' class='btn btn-success'>⬇️ Download CSV</a>
            <a href='/download_excel?buffer_id={buffer_id}' class='btn btn-success'>⬇️ Download Excel</a>
        </div>
        <br><br>
        <h3>🔍 Preview of Results</h3>
        <div class="table-container">
            {table_html}
        </div>
    </body>
    </html>
    """
    

@app.route("/download_csv")
def download_csv():
    buffer_id = request.args.get("buffer_id")
    if not buffer_id or buffer_id not in buffer_store:
        return "CSV not found", 404

    csv_data = buffer_store[buffer_id]["csv"]
    response = make_response(csv_data)
    response.headers["Content-Disposition"] = "attachment; filename=output.csv"
    response.headers["Content-Type"] = "text/csv"
    return response


@app.route("/download_excel")
def download_excel():
    buffer_id = request.args.get("buffer_id")
    if not buffer_id or buffer_id not in buffer_store:
        return "Excel file not found", 404

    excel_data = buffer_store[buffer_id]["excel"]
    response = make_response(excel_data)
    response.headers["Content-Disposition"] = "attachment; filename=output.xlsx"
    response.headers["Content-Type"] = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return response


@app.route('/logout', methods=['POST'])
def logout():
    session.clear()  
    return '', 204  




if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=2489)



# -------------------------------------------------------------



#Rough old - working (1) --> normal session
# @app.route("/", methods=['POST', 'GET'])
# def query_view():
#     """
#     function for interacting with chatbot

#     """

   
#     if 'session_id' not in session:
#         session.clear()  # Clear any existing data
#         session['session_id'] = str(uuid.uuid4())  # Assign a unique session ID
#         session['available_years'] = get_available_years(db_config)  # Pre-load years

#     if 'chat_history' not in session:
#         session['chat_history'] = []  # Initialize chat history for the session
#         session['sql_latest_5_history'],session['rag_latest_5_history'] = list(),list()

#     # 👇 Check if it's an AJAX GET (from JS), not a browser page load
#     if request.method == 'GET' and request.headers.get('X-Requested-With') == 'XMLHttpRequest':
#         return jsonify({'history': session['chat_history']})

#     if request.method == 'POST':
#         session['sql_latest_5_history'] = session['sql_latest_5_history'][-5:]
#         print(session['chat_history'])
#         user_query = request.form['prompt']
#         user_query = normalize_symbols(user_query)

#         # Handle initial response
#         is_response, result = handle_initial_response(user_query, db_config, session)
#         if is_response:
#             return result  # This is a Flask response object
        
#         # Continue with normal processing
#         user_query = result  # This is the processed query string
        
#         # Get response from GPT - ensure tables_decider is always a string
#         tables_decider_response = db_n_table_decider(user_query)
#         tables_decider = tables_decider_response if isinstance(tables_decider_response, str) else str(tables_decider_response)
        
#         llm1_response = chatgpt_chat(messages=[{"role": "user", "content": tables_decider}], model="gpt-4o")
#         db_with_tables = reformat_json_response(llm1_response)

#         if len(session['sql_latest_5_history'])==0:

#             sql_schema_for_tables = get_mysql_db_table_schema(db_config=db_config, db_with_tables=db_with_tables)
#             sql_prompt = sql_prompt_generator(user_query=user_query, sql_schema_for_tables=sql_schema_for_tables)
#             sql_query_dict = chatgpt_chat(messages=[{"role": "user", "content": sql_prompt}],model="gpt-4o")
#             sql_query = reformat_json_response(sql_query_dict)['sql_query']
#             sql_result = execute_query(db_config, sql_query)
#         else:
#             system_message =  (
#                 "You are an SQL-focused AI assistant that generates context-aware SQL queries. "
#                 "Your task is to analyze the user's current query alongside chat history, "
#                 "which includes prior SQL queries/results and user messages. "
#                 "When the user refers to past results (e.g., 'his age' or 'those orders'), "
#                 "identify the exact entity/condition from chat history and use it to reconstruct a complete SQL query."
#             )
#             formatted_history = []
#             for sql_messages in session['sql_latest_5_history']:
#                 for messgae in sql_messages:
#                     for key, value in messgae.items():
#                         formatted_history.append(f"{key}:{value}")

#             formatted_history = "\n".join(formatted_history)

#             sql_schema_for_tables = get_mysql_db_table_schema(db_config=db_config, db_with_tables=db_with_tables)
#             sql_prompt = sql_prompt_generator(user_query=user_query, sql_schema_for_tables=sql_schema_for_tables)            
#             llm2_prompt = (
#             f"Role: {system_message}\n"
#             " Instructions\n"
#             "1. Contextual Analysis: Review chat history to identify entities, values, and relevant context for the current query.\n"
#             "2. Reference Resolution: Resolve ambiguous references (e.g., 'them', 'that department') by linking them back to specific entities from previous interactions. If the user asks a follow-up question using phrases like 'now show me', 'their','them', 'his', 'those','the department', or 'it', resolve the reference by tracing back to previous queries and results. Always preserve the context and structure of the conversation.\n"
#             "3. Query Reconstruction: Reformulate the user's query into a fully qualified SQL statement, ensuring clarity and accuracy by incorporating relevant historical context.\n"
            
#             " Chat History (Use for Context)\n"
#             f"{formatted_history}\n\n"

#             " Current User Query along with SQL database schema\n"
#             f"schema: {sql_prompt}\n\n"
#             f"Query: {user_query}\n"

#             "Note"
#             "If 'it' is mentioned in the query and context is present then understand the context and generate query likewise"
#             "Output Format\n"
#             "Return **ONLY** a JSON object with these details:\n\n"
#             "{\n"
#                 "'sql_query': 'your_generated_query',\n"
#                 "'context_used': ['entity_from_history_1', 'entity_from_history_2']\n"
#             "}\n\n")

#             sql_query_dict = chatgpt_chat(messages=[{"role": "user", "content": llm2_prompt}],model="gpt-4o")
#             sql_query = reformat_json_response(sql_query_dict)['sql_query']
#             sql_result = execute_query(db_config, sql_query)

#         if sql_result:
#             # Prepare llm3 prompt with SQL execution result
#             result_to_display = sql_result[:5] if len(sql_result) > 5 else sql_result
#             llm3_prompt = (
#                 "You are a responder LLM. \n\n"
#                 "Based on the user's query and the SQL query execution result below, provide a natural language answer that is informative and references the SQL result when needed.\n\n"
#                 "If query response has salary, mention salary in INR not in dollar."
#                 "Answer shortly \n\n"
#                 f"User Query: {user_query}\n\n"
#                 f"Result: {result_to_display}")

#             llm3_response = chatgpt_chat(messages=[{"role": "user","content": llm3_prompt}],model="gpt-4o")

#             pretty_sql = sqlparse.format(sql_query, reindent=True, keyword_case='upper')
#             formatted_sql_html = f"<pre><code>{pretty_sql}</code></pre>" 

#             # Show CSV preview if many rows
#             if len(sql_result) > 5:

#                 # Store in memory with unique key
#                 buffer_id = str(uuid.uuid4())
#                 csv_buffer, excel_buffer = generate_file_buffers(sql_result)

#                 # Store in global dictionary instead of session
#                 buffer_store[buffer_id] = {
#                     "csv": csv_buffer.getvalue(),
#                     "excel": excel_buffer.getvalue()
#                     }
                
#                 # Preview/download links using key
#                 preview_links = f"""
#                 <br>
#                 <div style="padding: 15px; background-color: #f8f9fa; border-radius: 10px; box-shadow: 0 0 10px rgba(0,0,0,0.05);">
#                     <p>📄 Too many rows to display here:</p>
#                     <a href='/preview_csv?buffer_id={buffer_id}' target="_blank" class='btn btn-primary btn-sm'>🔍 Preview Results</a><br>
#                     <a href='/download_csv?buffer_id={buffer_id}' target='_blank' class='btn btn-success btn-sm'>⬇️ Download CSV</a><br>
#                     <a href='/download_excel?buffer_id={buffer_id}' target='_blank' class='btn btn-success btn-sm'>⬇️ Download Excel</a><br>
#                 </div>
#                 """

#                 response = llm3_response + preview_links + "<br><br><strong>SQL Query:</strong>" + formatted_sql_html
#             else:
#                 response = llm3_response + "<br><br><strong>SQL Query:</strong>" + formatted_sql_html

#             session['sql_latest_5_history'].append([{"role":"user", "message":user_query},{"role": "assistant", "message": response}])
#             session['sql_latest_5_history'] = list(session['sql_latest_5_history']) 
#         else:
#             # Handle case when sql_result is None/empty
#             response = "I couldn't retrieve any results for your query. Please try rephrasing."

#         # Append user input and bot response to session history
#         session['chat_history'].append({"role": "user", "content": user_query})
#         session['chat_history'].append({"role": "assistant", "content": response}) 
#         session.modified = True                                         # Ensure session updates are saved
#         return jsonify({'response': response, 'history': session['chat_history']})
#     return render_template('chat.html', chat_history=session['chat_history'])