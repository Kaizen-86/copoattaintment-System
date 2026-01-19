
import sqlite3

def check_schema():
    conn = sqlite3.connect('attainment.db')
    cursor = conn.cursor()
    cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='student_marks_history'")
    schema = cursor.fetchone()
    conn.close()
    
    if schema:
        print(schema[0])
    else:
        print("Table not found")

if __name__ == "__main__":
    check_schema()
