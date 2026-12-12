"""
reset_password.py - list PiFlix users, or set a new password / approve an account.

Usage (run in the folder that contains app.py):
    python reset_password.py                      list users and find the database
    python reset_password.py USERNAME NEWPASSWORD set a new password and approve the user
    python reset_password.py --demote USERNAME    make that account a normal user (not admin)
Close PiFlix first (or just restart it afterwards).
"""
import os
import sqlite3
import sys

from werkzeug.security import generate_password_hash

HERE = os.path.dirname(os.path.abspath(__file__))
CANDIDATES = [os.path.join(HERE, "instance", "piflix.db"), os.path.join(HERE, "piflix.db")]
found = [p for p in CANDIDATES if os.path.exists(p)]

if not found:
    print("No piflix.db found. PiFlix will create an empty one on first start;")
    print("then open /register - the FIRST account registered becomes the admin.")
    sys.exit(0)

for path in found:
    print(f"\nDatabase: {path}")
    con = sqlite3.connect(path)
    try:
        users = con.execute("select id, username, role, status from user").fetchall()
    except sqlite3.Error as e:
        print("  (no user table yet:", e, ")")
        continue
    for u in users:
        print(f"  id={u[0]}  username={u[1]}  role={u[2]}  status={u[3]}")
    if len(sys.argv) == 3 and sys.argv[1] == "--demote":
        cur = con.execute("update user set role='user' where username=?", (sys.argv[2],))
        con.commit()
        print(f"  -> '{sys.argv[2]}' is now a normal user" if cur.rowcount else f"  -> user '{sys.argv[2]}' not found")
    elif len(sys.argv) == 3:
        name, new_pw = sys.argv[1], sys.argv[2]
        cur = con.execute(
            "update user set password_hash=?, status='approved' where username=?",
            (generate_password_hash(new_pw), name))
        con.commit()
        print(f"  -> password set and approved for '{name}'" if cur.rowcount else f"  -> user '{name}' not found")
    con.close()

if len(sys.argv) != 3:
    print("\nTo reset:  python reset_password.py USERNAME NEWPASSWORD")
    print("To demote: python reset_password.py --demote USERNAME")