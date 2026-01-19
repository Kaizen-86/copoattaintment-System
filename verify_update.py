
import sqlite3
import json
import datetime

DB_FILE = 'attainment.db'

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def simulate_teacher_confirm(roll_no, student_name, marks_value):
    conn = get_db()
    subject = "TestSub"
    class_name = "TestClass"
    user = "Teacher1"
    season = "Winter 2026" # Consistent season
    
    # Simulate confirm_marks logic
    marks_data = {"Q1": marks_value}
    total = marks_value
    
    # 1. Update Moderation
    conn.execute("INSERT OR REPLACE INTO moderation (subject, class_name, original_teacher, status, is_confirmed, submitted_at) VALUES (?, ?, ?, 'confirmed', 1, ?)",
                 (subject, class_name, user, datetime.datetime.now().isoformat()))
    
    # 2. Update History
    print(f"Teacher confirming marks: {marks_value} for {roll_no}")
    conn.execute("""INSERT OR REPLACE INTO student_marks_history 
                   (roll_no, student_name, subject, class_name, semester, season, exam_type, marks_data, total_marks, entered_by, finalized_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (roll_no, student_name, subject, class_name, 1, season, 'marks',
                 json.dumps(marks_data), total, user, datetime.datetime.now().isoformat()))
    conn.commit()
    conn.close()

def simulate_admin_view(roll_no):
    conn = get_db()
    # Simulate get_atkt_students logic
    rows = conn.execute("""SELECT * FROM student_marks_history 
                          WHERE roll_no = ? AND subject='TestSub'""", (roll_no,)).fetchall()
    conn.close()
    
    if rows:
        r = rows[0]
        print(f"Admin sees: Total Marks = {r['total_marks']}")
        return r['total_marks']
    else:
        print("Admin sees: No record")
        return None

# --- TEST ---
print("--- START TEST ---")
r_no = "TEST_001"
s_name = "Test Student"

# Step 1: Teacher sets marks to 20 (Fail - ATKT)
simulate_teacher_confirm(r_no, s_name, 20.0)
m1 = simulate_admin_view(r_no)

# Step 2: Teacher updates marks to 50 (Pass)
simulate_teacher_confirm(r_no, s_name, 50.0)
m2 = simulate_admin_view(r_no)

if m1 == 20.0 and m2 == 50.0:
    print("SUCCESS: Marks updated correctly in database.")
else:
    print(f"FAILURE: Expected 20.0 then 50.0, got {m1} then {m2}")
