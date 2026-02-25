import mysql.connector
from faker import Faker

fake = Faker()

# Connect to MySQL
airline_conn = mysql.connector.connect(
    host='localhost',
    user='root',
    password='sumit@0075',
    database='airline_system'
)
airline_cursor = airline_conn.cursor()



# Step 1: Create airline table
create_table_sql = """
CREATE TABLE IF NOT EXISTS airline (
    airline_id INT AUTO_INCREMENT PRIMARY KEY,
    airline_name VARCHAR(100) NOT NULL,
    country VARCHAR(100) NOT NULL
);
"""
airline_cursor.execute(create_table_sql)
print("✅ Created 'airline' table.")

# Step 2: Insert 5 global airlines
airlines_data = [
    ("Air India", "India"),
    ("Emirates", "United Arab Emirates"),
    ("Lufthansa", "Germany"),
    ("Delta Air Lines", "United States"),
    ("Qantas", "Australia")
]

insert_sql = "INSERT INTO airline (airline_name, country) VALUES (%s, %s);"
airline_cursor.executemany(insert_sql, airlines_data)
airline_conn.commit()

print("✅ Inserted 5 airlines into 'airline' table.")

# Step 3: Close cursor and connection
airline_cursor.close()
airline_conn.close()
print("🔌 MySQL connection closed.")




