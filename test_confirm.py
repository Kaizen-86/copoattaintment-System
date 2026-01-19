
import sqlite3
import json
import pandas as pd

DB_FILE = 'attainment.db'

def get_db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def load_marks_from_db(subject, class_name, season=None):
    conn = get_db()
    if season:
        rows = conn.execute("SELECT * FROM marks WHERE subject=? AND class_name=? AND season=?", (subject, class_name, season)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM marks WHERE subject=? AND class_name=?", (subject, class_name)).fetchall()
    conn.close()
    if not rows: return None
    data = []
    for row in rows:
        marks = json.loads(row['marks_data'])
        marks['Roll_No'] = row['roll_no']
        marks['Student_Name'] = row['student_name']
        data.append(marks)
    return pd.DataFrame(data)

def simulate_confirm_marks():
    subject = 'DBMS'
    class_name = 'FYIT'
    user = 'TestUser'
    
    # Load marks like confirm_marks does
    marks_df = load_marks_from_db(subject, class_name)
    
    if marks_df is None or marks_df.empty:
        print("No marks found")
        return
    
    print(f"DataFrame columns: {list(marks_df.columns)}")
    print(f"Found {len(marks_df)} students")
    
    conn = get_db()
    semester = '1'  # Default
    season = 'Winter2026'
    
    saved_count = 0
    for _, row in marks_df.iterrows():
        # Extract Roll No - use direct column access since load_marks_from_db sets 'Roll_No'
        roll_no = ''
        student_name = ''
        
        if 'Roll_No' in row.index:
            roll_no = str(row['Roll_No']).strip()
        if 'Student_Name' in row.index:
            student_name = str(row['Student_Name']).strip()
        
        # Skip invalid rows
        if not roll_no or roll_no == 'nan':
            print(f"Skipping invalid row: roll_no='{roll_no}'")
            continue
            
        # Clean marks data - exclude Roll_No and Student_Name columns
        marks_data = {}
        total = 0
        for k in row.index:
            if k not in ['Roll_No', 'Student_Name']:
                v = row[k]
                # Handle NaN/None
                if pd.isna(v): 
                    v = 0
                marks_data[k] = v
                if isinstance(v, (int, float)):
                    total += v
        
        print(f"Saving: {roll_no} - {student_name}, Total: {total}")
        
        conn.execute("""INSERT OR REPLACE INTO student_marks_history 
                       (roll_no, student_name, subject, class_name, semester, season, exam_type, marks_data, total_marks, entered_by, finalized_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (roll_no, student_name, subject, class_name, semester, season, 'marks',
                     json.dumps(marks_data), total, user, '2026-01-14T22:45:00'))
        saved_count += 1
    
    conn.commit()
    conn.close()
    print(f"Saved {saved_count} students to history")

if __name__ == "__main__":
    simulate_confirm_marks()
    
    # Verify
    conn = get_db()
    rows = conn.execute("SELECT roll_no, student_name, total_marks FROM student_marks_history WHERE subject='DBMS'").fetchall()
    print("\n--- Verification ---")
    for r in rows:
        print(f"Roll: {r['roll_no']}, Name: {r['student_name']}, Total: {r['total_marks']}")
