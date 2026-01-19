import os
import pymysql
from urllib.parse import urlparse
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.environ.get('DATABASE_URL')
if not DATABASE_URL:
    print("Error: DATABASE_URL not found in environment.")
    exit(1)

print(f"Connecting to: {DATABASE_URL}")

parsed = urlparse(DATABASE_URL)
host = parsed.hostname or 'localhost'
port = parsed.port or 3306
user = parsed.username
password = parsed.password
database = parsed.path.lstrip('/')

try:
    conn = pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database or None
    )
    print("\n✅ Successfully connected to MySQL Server!")
    
    with conn.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        version = cursor.fetchone()
        print(f"Server Version: {version[0]}")
        
        if database:
            print(f"\nChecking database: {database}")
            # Check if database exists
            cursor.execute("SHOW DATABASES LIKE %s", (database,))
            if not cursor.fetchone():
                print(f"⚠️  Database '{database}' does not exist yet.")
                print("You may need to create it:\nCREATE DATABASE copoattainment;")
            else:
                # List tables
                cursor.execute(f"USE {database}")
                cursor.execute("SHOW TABLES")
                tables = cursor.fetchall()
                print(f"\nEntities (Tables) in '{database}':")
                if not tables:
                    print("  (No tables found)")
                else:
                    for table in tables:
                        print(f"  - {table[0]}")
        else:
             print("\nNo database specified in URL path.")
             
    conn.close()

except pymysql.MySQLError as e:
    print(f"\n❌ Connection Failed: {e}")
except Exception as e:
    print(f"\n❌ An error occurred: {e}")
