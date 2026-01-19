import os
import pymysql
from urllib.parse import urlparse
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.environ.get('DATABASE_URL')

def get_connection():
    parsed = urlparse(DATABASE_URL)
    return pymysql.connect(
        host=parsed.hostname or 'localhost',
        port=parsed.port or 3306,
        user=parsed.username,
        password=parsed.password,
        database=parsed.path.lstrip('/'),
        cursorclass=pymysql.cursors.DictCursor
    )

def print_table_data(table_name, limit=5):
    try:
        conn = get_connection()
        with conn.cursor() as cursor:
            print(f"\n--- Data from {table_name} (Limit {limit}) ---")
            cursor.execute(f"SELECT * FROM {table_name} LIMIT %s", (limit,))
            rows = cursor.fetchall()
            if not rows:
                print("(No data found)")
            else:
                for row in rows:
                    print(row)
        conn.close()
    except Exception as e:
        print(f"Error reading {table_name}: {e}")

if __name__ == "__main__":
    print(f"Using Database URL: {DATABASE_URL}")
    print("Attempting to fetch data...")
    
    # Check key tables
    print_table_data('moderation')
    print_table_data('marks')
    print_table_data('verification')
