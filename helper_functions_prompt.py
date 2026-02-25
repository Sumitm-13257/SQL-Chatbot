from helper_functions_gpt import chatgpt_chat, reformat_json_response

import re

# Global symbol replacement dictionary
SYMBOL_REPLACEMENTS = {
    "&": "and",
    "+": "and",
    "/": "or",
    "|": "or",
    "&&": "and",
    "||": "or",
    "=": "equals",
    "!=": "not equals"
}

def normalize_symbols(text):
    """
    Replace symbolic operators with natural language equivalents using SYMBOL_REPLACEMENTS.
    """
    for symbol, replacement in SYMBOL_REPLACEMENTS.items():
        # Use regex to ensure clean substitution with spacing
        pattern = re.compile(rf'\s*{re.escape(symbol)}\s*')
        text = pattern.sub(f' {replacement} ', text)
    return re.sub(r'\s+', ' ', text).strip()


def sql_prompt_generator(user_query, sql_schema_for_tables):
    prompt = f"""
    You are a MySQL expert generating fully-qualified queries for an airline system. Follow these rules:

    1. DATABASE QUALIFICATION:
    - ALWAYS use database.table.column format
    - Valid databases: flights_system, passenger_system, airline_system
    - Example: SELECT * FROM flights_system.flights

    2. DATE HANDLING:
    - For datetime columns, always use DATE() function when comparing dates
    - Available datetime columns:
      * flights_system.flight_status.takeoff_time
      * flights_system.flight_status.landing_time
    - Available date columns:
      * passenger_system.passengers.dob
      * airline_system.airplane_status.maintenance_date

    3. JOIN SYNTAX:
    - Always qualify both sides: 
      flights_system.flights.flight_id = passenger_system.flight_passengers.flight_id
    - Common join paths:
      - flights ↔ flight_status ↔ flight_passengers ↔ passengers
      - flights ↔ airplane_status

    4. PASSENGER COUNT:
    - Always use: COUNT(DISTINCT passenger_system.flight_passengers.passenger_id)
    - Join through flight_passengers table

    5. STRICT OUTPUT:
    - Only return JSON with 'sql_query' key
    - No explanations or additional text

    KEY PHRASES TO DETECT:
    - "addition of passengers on date X and Y" → SUM across dates
    - "total passengers on both dates" → SUM across dates
    - "compare dates X and Y" → Separate counts

      MATHEMATICAL OPERATION MAPPING:
    - "addition", "sum", "total", "combined" → SUM()
    - "subtraction", "difference", "compare" → subtraction in SELECT
    - "multiplication", "product", "times" → multiplication in SELECT
    - "division", "ratio", "per" → division in SELECT
    - "count", "how many" → COUNT()
    - Default: Return individual values
    - Addition/Sum: Use COUNT(DISTINCT) for passenger totals
    - Subtraction/Difference: Use DATEDIFF() for dates or simple subtraction
    - Division/Ratio: Use division with NULLIF to prevent divide-by-zero
    
    RULES:
    1. For addition/total requests:
       - Use single SUM query without GROUP BY
       - Return one row with total count
    
    2. For comparison requests:
       - Use GROUP BY date
       - Return multiple rows

    1. For date ranges: WHERE DATE(col) BETWEEN...
    2. For totals: Single COUNT(DISTINCT)
    3. For comparisons: Use subqueries or CASE statements

    1. Detect mathematical terms in query
    2. Apply corresponding SQL operations
    3. Always use valid SQL syntax
    4. Never nest aggregate functions
    5. Qualify all columns with database.table

    ### INSTRUCTIONS:
    - DO NOT use PostgreSQL syntax like `FILTER (WHERE ...)`, `::date`, or `COUNT(...) WHERE ...`.
    - To compute differences between two conditional counts (e.g. passenger counts on two different dates), use **subqueries** or `SUM(CASE WHEN ...)` inside an aggregate function.
    - All column and table names should be qualified and match the schema.
    - Return **one complete SQL query** that can run directly in MySQL.

    
    --- ⚠️ INPUT VALIDATION RULES ---
    - If the user query contains gibberish, meaningless text, or is unrelated to SQL/database questions (e.g., "ksjdkj", "hello kitty", "random words"), 
      THEN return exactly: 
        {{
            "sql_query": "INVALID"
        }}
    - DO NOT try to guess or interpret unrelated input.
    - DO NOT output explanations or apologies.

    --- END INSTRUCTIONS ---
    

    Current Schema:
    {sql_schema_for_tables}

    Generate a query for:
    "{user_query}"
    """
    print("Generated SQL prompt:", prompt)  # For debugging
    return prompt





def db_n_table_decider(user_query):
    """
    Enhanced analyzer that detects:
    - Greetings
    - Date queries needing year clarification 
    - Special 'available years' requests
    - Normal flight/passenger queries
    """
    if ("available years" in user_query.lower() or 
        "what years" in user_query.lower() or
        "which years" in user_query.lower() or
        "list years" in user_query.lower()):
        return {
            "special_query": True,
            "response": "I'll check which years we have flight data for...",
            "action": "get_available_years"
        }

    # Let the LLM analyze the query intent first
    intent_analysis_prompt = f"""
    Analyze this user query and classify its intent:

    Possible Intent Types:
    1. GREETING - Simple greetings like hello/hi
    2. DATE_QUERY_NEEDS_YEAR - Requests involving dates that need year clarification
    3. NORMAL_QUERY - All other flight/passenger queries

    Rules:
    - Classify as GREETING only for pure greetings with no query content
    - Classify as DATE_QUERY_NEEDS_YEAR if:
      * Contains relative dates (e.g., "21st May" without year)
      * Contains date ranges without years
      * Might need year disambiguation
    - Otherwise classify as NORMAL_QUERY

    Return JSON format:
    {{
        "intent": "GREETING|DATE_QUERY_NEEDS_YEAR|NORMAL_QUERY",
        "response": "Only for greeting/year clarification",
        "original_query": "Original query if needs followup"
    }}

    Query: {user_query}
    """

    # Get intent classification from LLM
    intent_response = chatgpt_chat(
        messages=[{"role": "user", "content": intent_analysis_prompt}],
        model="gpt-4o"
    )
    intent_data = reformat_json_response(intent_response)

    if intent_data["intent"] == "GREETING":
        return {
            "greeting": True,
            "response": "Hello! I'm your airline assistant. How can I help you today?"
        }
    
    if intent_data["intent"] == "DATE_QUERY_NEEDS_YEAR":
        return {
            "needs_year_confirmation": True,
            "response": (
                "I want to provide accurate flight information. "
                "Could you please specify which year you're interested in? "
                "(e.g., '2023' or '2024')"
            ),
            "original_query": user_query
        }

    prompt = f"""
    Analyze this airline query and return required databases/tables in JSON format.

    Database Structure:
    - flights_system: [flights, flight_status]
    - passenger_system: [flight_passengers, passengers]
    - airline_system: [airplane_status, airline, airplanes]

    Rules:
    1. Include flight_status for date/time queries
    2. Include flight_passengers for passenger counts
    3. Include airplane_status for maintenance queries
    4. Include 'airline' if the user query mentions airline names, countries, or airline_id
    5. IMPORTANT: 
       - The `flights` table does NOT have `airline_id` directly.
       - To access airline info for a flight, follow this join path:
         `flights_system.flights.airplane_id` → `airline_system.airplanes.airplane_id` → `airline_system.airplanes.airline_id` → `airline_system.airline.airline_id`
       - Use this indirect path whenever a query relates flights to airlines.

    Output format:
    {{
        "flights_system": ["tables..."],
        "passenger_system": ["tables..."],
        "airline_system": ["tables..."]
    }}

    Query: {user_query}
    """
    return prompt










# --------------------------------------------------------------

# Latest code -
# def db_n_table_decider(user_query):
    
#     # First check for greetings
#     if user_query.lower().strip() in ["hi", "hello", "hey", "greetings"]:
#         return {
#             "greeting": True,
#             "response": "Hello! How can I assist you with flight information today?"
#         }
    
#     # Proceed with normal table analysis for non-greeting queries
#     prompt = f"""
#     Analyze this airline query and return required databases/tables in JSON format.

#     Database Structure:
#     - flights_system:
#       * flights (flight details)
#       * flight_status (timing info with takeoff_time/landing_time)
#     - passenger_system:
#       * flight_passengers (flight-passenger mapping)
#       * passengers (passenger details)
#     - airline_system:
#       * airplane_status (maintenance dates)

#     Rules:
#     1. If query mentions dates/times, include flight_status
#     2. If query mentions passengers, include flight_passengers
#     3. For maintenance queries, include airplane_status

#     Based on this information, analyze the given user query and determine which tables are most relevant for answering it.

#             Table Summaries of passenger_system database:
#             - passengers: Stores personal and contact details of passengers, with unique passenger_id, email, and phone
#             - flight_passengers: Links passengers to flights with seat assignments, referencing both passengers and flights
#             - connecting_flights: Tracks connecting flight details for passengers, linking main and connecting flights with optional notes.
#             Task:
#             Analyze the user query in the context of the table descriptions above. Based on the keywords, intent, and expected data involved, identify which tables are necessary to answer the query.
           
            

#     Output format (JSON only) for normal queries:
#     {{
#         "flights_system": ["flights", "flight_status"],
#         "passenger_system": ["flight_passengers"]
#     }}

#     Output format for greetings:
#     {{
#         "greeting": true,
#         "response": "your_greeting_response"
#     }}


#     Query: {user_query}
#     """
#     return prompt



# Old Code -
# def sql_prompt_generator(user_query, sql_schema_for_tables):
#     sql_prompt = (
#         "You are an advanced SQL query generator.\n"
#         "Your job is to convert natural language user queries into syntactically correct MySQL queries using the schema(s) below:\n\n"
#         f"{sql_schema_for_tables}\n\n"

#         "Instructions:\n"
#         "- If the user query mentions or implies **dates**, always check the schema for columns with type DATE or DATETIME.\n"
#         "- If a DATETIME column is used for filtering or grouping by date, always extract the date part only using `DATE(column_name)`.\n"
#         "- Assume the user always intends to compare just the **date**, not the full timestamp, even if they don’t explicitly say so.\n"
#         "- Choose the most contextually relevant DATE or DATETIME column. For example, use `landing_time` for arrival-based queries.\n"
#         "- Generate a MySQL query that includes the database name: e.g., SELECT * FROM db_name.table_name;\n"
#         "- Use LOWER(col) = LOWER(val) for all string comparisons to make them case-insensitive.\n"
#         "- Include GROUP BY if there are aggregations (like COUNT).\n"
#         "- Add LIMIT 10 if the user didn't specify a limit but the result is a list.\n"
#         "- Only return a valid JSON object with one key: `sql_query`.\n"
#         "- Do NOT include any explanations or extra text.\n\n"
#         f"User Query: {user_query}"
#     )

#     print(sql_prompt)
#     return sql_prompt





# def db_n_table_decider(user_query):
#     db_table_dict = f"""
#         You are an assistant that identifies required databases and tables to answer a user's query.

#         Schema:
#         - flights_system:
#             - flights: includes columns like flight_id (INT), landing_time (DATETIME), scheduled_departure (DATETIME)
#             - flight_status: includes columns like actual_landing (DATETIME), delay_minutes (INT)

#         - passenger_system:
#             - flight_passengers: includes flight_id, passenger_id
#             - passengers: includes name, email, etc.

#         Instructions:
#         - If the query mentions or implies **dates/times** without specifying column names, infer relevant tables that contain DATE or DATETIME fields like `landing_time`, `scheduled_departure`, etc.
#         - Do NOT guess. Only return relevant tables.

#         Output Format:
#         {{
#             "db1": ["table1", "table2"],
#             "db2": ["table3"]
#         }}

#         User Query: {user_query}
#     """
#     return db_table_dict


#-------------------------------------------------------------------------