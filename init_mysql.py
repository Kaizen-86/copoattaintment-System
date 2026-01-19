from dotenv import load_dotenv
load_dotenv()  # Load BEFORE importing db so DATABASE_URL is set

import db
import sys

print("Initializing database tables...")
try:
    if not db.USE_MYSQL:
        print("WARNING: db.py is NOT configured for MySQL. Checking why...")
        import os
        print(f"DATABASE_URL: {os.environ.get('DATABASE_URL')}")
        print(f"pymysql available: {db.MYSQL_AVAILABLE}")
    
    db.init_db()
    print("✅ Database tables created successfully!")
except Exception as e:
    print(f"❌ Error initializing database: {e}")
    sys.exit(1)
