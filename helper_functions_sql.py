import mysql.connector
import json
from flask import jsonify
from helper_functions_prompt import db_n_table_decider
import re, os
import pandas as pd 
from io import BytesIO, StringIO



def get_mysql_db_table_schema(db_config, db_with_tables):
    """
    Connects to a MySQL server and returns CREATE TABLE statements as plain text
    for specified tables across multiple databases.

    Parameters:
        db_config (dict): MySQL connection config (host, user, password).
        db_with_tables (dict): { database_name: [table1, table2, ...] }

    Returns:
        str: SQL script with CREATE TABLE statements for all tables.
    """
    conn = mysql.connector.connect(**db_config)
    cursor = conn.cursor()

    schema_text = ""

    for db_name, tables in db_with_tables.items():
        try:
            cursor.execute(f"USE `{db_name}`;")
            schema_text += f"\n-- Database: {db_name}\n"
        except mysql.connector.Error as err:
            schema_text += f"\n-- Error using database {db_name}: {err}\n"
            continue

        for table in tables:
            try:
                cursor.execute(f"SHOW CREATE TABLE `{table}`;")
                result = cursor.fetchone()
                if result:
                    schema_text += f"\n-- Table: {table}\n{result[1]};\n"
            except mysql.connector.Error as err:
                schema_text += f"\n-- Error fetching CREATE TABLE for {table}: {err}\n"

    cursor.close()
    conn.close()
    return schema_text

    


def execute_query(db_config, query):
    """
    Executes a SQL query using mysql.connector and returns the result as a list of dictionaries.
    In case of errors, returns a dictionary with an "error" key.
    """
    try:
        conn = mysql.connector.connect(**db_config)
        cursor = conn.cursor(dictionary=True)
        cursor.execute(query)
        result = cursor.fetchall()
        cursor.close()
        conn.close()
        return result
    except Exception as e:
        return {"error": str(e)}
    

    
def get_available_years(db_config):
    """Query database for distinct years in flight data"""
    query = """
    SELECT DISTINCT YEAR(takeoff_time) AS year 
    FROM flights_system.flight_status
    ORDER BY year DESC
    """
    results = execute_query(db_config, query)

    if isinstance(results, dict) and "error" in results:
        print("Error in get_available_years:", results["error"])
        return ["No year data available"]

    return [str(row['year']) for row in results] if results else ["No year data available"]

        

def handle_response(initial_response, db_config, session):
    """
    Unified response handler for special queries
    Now includes year availability handling
    """
    if isinstance(initial_response, dict) and initial_response.get("special_query"):
        if initial_response.get("action") == "get_available_years":
            available_years = get_available_years(db_config)
            response_text = f"We have data for: {', '.join(available_years)}"
            session['available_years'] = available_years
            return {
                'response': response_text,
                'history': session.get('chat_history', [])
            }
    
    # Default return if no special query matched
    return {
        'response': "Sorry, I couldn't process your request.",
        'history': session.get('chat_history', [])
    }


def handle_initial_response(user_query, db_config, session):
    """
    Handles the initial processing of user query including:
    - Greetings
    - Special queries (like year availability)
    - Year clarification flows
    Returns either:
    - A Flask jsonify response (for immediate returns)
    - The processed user_query (for normal flow continuation)
    """
    initial_response = db_n_table_decider(user_query)
    
    # Handle greetings
    if isinstance(initial_response, dict) and initial_response.get("greeting"):
        session['chat_history'].append({"role": "user", "content": user_query})
        session['chat_history'].append({"role": "assistant", "content": initial_response["response"]})
        # session.modified = True
        return True, {
            'response': initial_response["response"],
            'history': session['chat_history']
        }
    
    # Handle special queries
    if isinstance(initial_response, dict) and initial_response.get("special_query"):
        response_data = handle_response(initial_response, db_config, session)
        session['chat_history'].append({"role": "user", "content": user_query})
        session['chat_history'].append({"role": "assistant", "content": response_data['response']})
        # session.modified = True
        return True, response_data

    # Handle year clarification
    if isinstance(initial_response, dict) and initial_response.get("needs_year_confirmation"):
        session['pending_year_clarification'] = {
            'original_query': initial_response["original_query"],
            'follow_up_count': 0
        }
        session['chat_history'].append({"role": "user", "content": user_query})
        session['chat_history'].append({"role": "assistant", "content": initial_response["response"]})
        # session.modified = True
        return True, {
            'response': initial_response["response"],
            'history': session['chat_history'],
            'needs_clarification': True
        }
    
    # Handle year follow-up
    if 'pending_year_clarification' in session:
        clarification = session['pending_year_clarification']
        clarification['follow_up_count'] += 1
        
        if not user_query.strip().isdigit() or len(user_query.strip()) != 4:
            if clarification['follow_up_count'] >= 2:
                session.pop('pending_year_clarification')
                response = "I couldn't determine the year. Please ask again with the year specified."
                session['chat_history'].append({"role": "assistant", "content": response})
                # session.modified = True
                return True, {
                    'response': response,
                    'history': session['chat_history']
                }
            
            response = "Please provide a valid 4-digit year (e.g., 2023 or 2024)"
            session['chat_history'].append({"role": "assistant", "content": response})
            # session.modified = True
            return True, {
                'response': response,
                'history': session['chat_history'],
                'needs_clarification': True
            }
        
        original_query = session.pop('pending_year_clarification')['original_query']
        return False, f"{original_query} in year {user_query.strip()}"
    
    return False, user_query



def correct_invalid_sql(query):
    """
    Fixes known bad SQL patterns like COUNT(...) WHERE ... (PostgreSQL style)
    and replaces with MySQL-compatible subqueries.
    """
    # Fix COUNT(...) WHERE ... to subqueries
    bad_pattern = re.findall(r"COUNT\(DISTINCT .*?\) WHERE DATE\(.*?\) = '(\d{4}-\d{2}-\d{2})'", query)
    if bad_pattern:
        dates = bad_pattern
        base_query = """
            (SELECT COUNT(DISTINCT passenger_system.flight_passengers.passenger_id)
             FROM flights_system.flights
             JOIN flights_system.flight_status ON flights_system.flights.flight_id = flights_system.flight_status.flight_id
             JOIN passenger_system.flight_passengers ON flights_system.flights.flight_id = passenger_system.flight_passengers.flight_id
             WHERE DATE(flights_system.flight_status.takeoff_time) = '{date}')
        """
        subqueries = []
        for date in dates:
            subqueries.append(base_query.format(date=date).strip())
        # Replace original pattern with fixed format
        if len(subqueries) == 2:
            query = f"SELECT {subqueries[0]} AS passenger_count_1, {subqueries[1]} AS passenger_count_2, ({subqueries[0]} - {subqueries[1]}) AS passenger_count_difference"
    return query


def generate_file_buffers(sql_result):
    df = pd.DataFrame(sql_result)

    # CSV buffer
    csv_buffer = StringIO()
    df.to_csv(csv_buffer, index=False)
    csv_buffer.seek(0)

    # Excel buffer
    excel_buffer = BytesIO()
    df.to_excel(excel_buffer, index=False, engine='openpyxl')
    excel_buffer.seek(0)

    return csv_buffer, excel_buffer


#--------------------------------------------------------


## Rough -

# def get_relevant_date_column(user_query):
#     """Determine which date column to use based on query context"""
#     query = user_query.lower()
#     if "takeoff" in query or "depart" in query:
#         return "flights_system.flight_status.takeoff_time"
#     elif "landing" in query or "arriv" in query:
#         return "flights_system.flight_status.landing_time"
#     elif "birth" in query or "dob" in query or "age" in query:
#         return "passenger_system.passengers.dob"
#     else:  # Default to takeoff time
#         return "flights_system.flight_status.takeoff_time"




## Old Existing Code - 
# def get_mysql_table_schema(db_config, tables):
#     """
#     Connects to a MySQL database and returns the CREATE TABLE statements for the specified tables.

#     Parameters:
#         host (str): Hostname or IP of the MySQL server.
#         user (str): MySQL username.
#         password (str): MySQL password.
#         database (str): Name of the database.
#         tables (list): List of table names to fetch CREATE TABLE statements for.

#     Returns:
#         dict: Dictionary with table names as keys and their CREATE TABLE SQL statements as values.
#     """
#     conn = mysql.connector.connect(**db_config)
#     cursor = conn.cursor()

#     schema = {}
#     for table in tables:
#         try:
#             # print(f"Fetching schema for: {table}")
#             cursor.execute(f"SHOW CREATE TABLE `{table}`;")
#             result = cursor.fetchone()
#             if result:
#                 schema[table] = result[1]
#         except mysql.connector.Error as err:
#             print(f"Error fetching CREATE TABLE for {table}: {err}")
#     cursor.close()
#     conn.close()
#     return schema

#---------------------------------------------------------------------------