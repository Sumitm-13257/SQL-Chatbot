import mysql.connector
import random

# Step 1: Connect to the airline_system DB
conn = mysql.connector.connect(
    host='localhost',
    user='root',
    password='aditya786',
    database='airline_system'
)
cursor = conn.cursor()

# Step 2: Add airline_id column if not already present
try:
    cursor.execute("ALTER TABLE airplanes ADD COLUMN airline_id INT;")
    print("✅ 'airline_id' column added to 'airplanes' table.")
except mysql.connector.Error as err:
    if "Duplicate column name" in str(err):
        print("ℹ️ 'airline_id' column already exists. Continuing...")
    else:
        raise

# Step 3: Get all airplane IDs
cursor.execute("SELECT airplane_id FROM airplanes;")
airplane_ids = [row[0] for row in cursor.fetchall()]

# Step 4: Randomly assign airline_id (1 to 5) to each airplane
updates = [(random.randint(1, 5), airplane_id) for airplane_id in airplane_ids]

# Step 5: Execute update statements
update_query = "UPDATE airplanes SET airline_id = %s WHERE airplane_id = %s"
cursor.executemany(update_query, updates)
conn.commit()

print(f"✅ Updated {len(updates)} airplanes with random airline_id (1–5).")

# Step 6: Close connection
cursor.close()
conn.close()
print("🔌 MySQL connection closed.")
