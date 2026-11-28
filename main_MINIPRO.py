from alerts import first_alert_msg, send_alert, second_alert_msg, call_contacts
import json
import os
import queue
import re
import sqlite3
import threading
import urllib.parse
import urllib.request
from datetime import datetime

# ----------------------------------------------------- LOCATION -------------------------------------------------
LOG_DIR = "logs"

# Hand-made list for the prototype. Edit these to real places near you.
NEARBY = {
    "hospital": [
        "Ruby Hall Clinic, Sassoon Road",
        "Jehangir Hospital, Sassoon Road",
        "Sassoon General Hospital",
        "Deenanath Mangeshkar Hospital, Erandwane",
    ],
    "police": [
        "Shivajinagar Police Station",
        "Deccan Gymkhana Police Station",
        "Pune City Police Control Room",
    ],
    "fire": [
        "Pune Fire Brigade HQ, Shivajinagar",
        "Bhawani Peth Fire Station",
        "NDA Chowk Fire Station",
    ],
}

HELPLINES = {"All emergencies": "112", "Police": "100",
             "Fire": "101", "Ambulance": "102"}

_log_file = None   # set only when the user turns recording on


def get_current_location(fallback=None):
    """Tries an automatic (approximate) lookup. Falls back to the saved address."""
    try:
        req = urllib.request.Request("https://ipinfo.io/json",
                                     headers={"User-Agent": "emergency-app"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode())
        if data.get("loc"):
            return data["loc"].replace(",", ", ")
    except Exception as e:
        print(f"[Location] Automatic lookup failed: {e}")
    if fallback:
        return str(fallback)
    return "Location unavailable"


def _is_coordinates(loc):
    return re.fullmatch(r"\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*", loc) is not None


def maps_link(loc):
    """Google Maps link helpers can tap to navigate."""
    try:
        if _is_coordinates(loc):
            lat, lng = [p.strip() for p in loc.split(",")]
            return f"https://www.google.com/maps?q={lat},{lng}"
        if loc and loc != "Location unavailable":
            q = urllib.parse.quote(loc)
            return f"https://www.google.com/maps/search/?api=1&query={q}"
    except Exception as e:
        print(f"[Location] Could not build Maps link: {e}")
    return "Maps link unavailable"


def nearby_places(loc, kind):
    """kind: 'hospital' | 'police' | 'fire'. Returns a list of names."""
    return NEARBY.get(kind, [])


def kind_for_emergency(emergency_type):
    return {"medical": "hospital", "police": "police", "fire": "fire"}.get(
        str(emergency_type).lower(), "hospital")


def show_nearby(loc, emergency_type=None):
    """Print nearby places, with the relevant kind first."""
    kinds = ["hospital", "police", "fire"]
    if emergency_type:
        first = kind_for_emergency(emergency_type)
        kinds.remove(first)
        kinds.insert(0, first)
    titles = {"hospital": "HOSPITALS", "police": "POLICE STATIONS",
              "fire": "FIRE STATIONS"}
    print("\n--- NEARBY HELP ---")
    for k in kinds:
        print(f"{titles[k]}:")
        for place in nearby_places(loc, k):
            print(f"  - {place}")
    print("HELPLINES: " + ", ".join(f"{n} {num}" for n, num in HELPLINES.items()))
    print("-------------------\n")


def _timed_yes_no(prompt, timeout=10):
    """Ask y/n. If no answer in `timeout` seconds, returns False (recording stays OFF)."""
    try:
        return timed_input(prompt, timeout).strip().lower() in ("y", "yes")
    except NoResponse:
        print("[Recording stays OFF]")
        return False


def ask_recording(emergency):
    """Ask the user if they want incident recording. Starts only if they say yes."""
    if _timed_yes_no("Turn ON incident recording? (y/n): "):
        start_recording(emergency)
        return True
    return False


def start_recording(emergency):
    """Create the log file. Call ONLY if the user turned recording on."""
    global _log_file
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        _log_file = os.path.join(LOG_DIR, f"incident_{stamp}.txt")
        log_event(f"Recording started. Type: {emergency.get('type')}, "
                  f"Name: {emergency.get('name')}, "
                  f"Location: {emergency.get('location')}")
        print(f"[Recording ON. Saving to {_log_file}]")
    except Exception as e:
        _log_file = None
        print(f"[Recording] Could not start: {e}")


def log_event(text):
    """Add one line to the log. Does nothing if recording is off."""
    if _log_file is None:
        return
    try:
        with open(_log_file, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%H:%M:%S}] {text}\n")
    except Exception as e:
        print(f"[Recording] Could not write log: {e}")


def is_recording():
    return _log_file is not None


# ---------------------------------------------- QUESTIONNAIRE --------------------------------------------------------
CHOICES = {"1": "YES", "2": "NO", "3": "UNKNOWN"}
TIMEOUT = 60   # seconds to wait for an answer during an emergency

QUESTIONS = {
    "MEDICAL_SELF": [
        ("breathing", "Can you breathe normally?"),
        ("bleeding",  "Are you bleeding heavily?"),
        ("move",      "Can you move?"),
        ("danger",    "Is there any danger around you (fire, unsafe place)?"),
    ],
    "MEDICAL_OTHER": [
        ("conscious", "Is the person conscious?"),
        ("breathing", "Are they breathing normally?"),
        ("bleeding",  "Are they bleeding heavily?"),
        ("move",      "Can they move safely?"),
        ("danger",    "Is there any danger around them?"),
    ],
    "BURGLARY": [
        ("safe",        "Are you safe right now?"),
        ("hurt",        "Are you hurt?"),
        ("inside",      "Is the intruder still inside?"),
        ("weapon",      "Does the intruder have a weapon?"),
        ("go_safe_loc", "Can you lock yourself in a room or reach a safe exit?"),
    ],
    "HARASSMENT": [
        ("safe",          "Are you safe right now?"),
        ("hurt",          "Are you hurt?"),
        ("harasser_near", "Is the person still near you or following you?"),
        ("weapon",        "Does the person have a weapon?"),
        ("safe_place",    "Can you move to a safe, crowded place?"),
    ],
    "FIRE": [
        ("danger",         "Are you in immediate danger (flames, heavy smoke, heat)?"),
        ("injury",         "Are you injured or burned?"),
        ("inside",         "Are you inside a building?"),
        ("people_trapped", "Are other people trapped or in danger?"),
        ("fire_spreading", "Is the fire spreading quickly?"),
    ],
    "FIRE_INSIDE": [
        ("near_exit", "Can you reach a safe exit or stairway?"),
    ],
    "FIRE_OUTSIDE": [
        ("building_vehicle", "Is the fire on/near buildings or vehicles?"),
    ],
}


class NoResponse(Exception):
    """Raised when the user does not answer within the time limit."""
    pass


_input_q = queue.Queue()
_reader_started = False


def _stdin_reader():
    """One background thread that reads every line the user types."""
    while True:
        try:
            line = input()
        except EOFError:
            return
        _input_q.put(line)


def timed_input(prompt="> ", timeout=None):
    """Like input(), but raises NoResponse if nothing is typed in `timeout` seconds."""
    global _reader_started
    if timeout is None:
        timeout = TIMEOUT
    if not _reader_started:
        threading.Thread(target=_stdin_reader, daemon=True).start()
        _reader_started = True
    print(prompt, end="", flush=True)
    try:
        return _input_q.get(timeout=timeout)
    except queue.Empty:
        print("\n[No response, continuing with the information available]")
        raise NoResponse


def all_unknown(key):
    """Answers for a whole question set, all marked UNKNOWN."""
    return {field: "UNKNOWN" for field, _ in QUESTIONS[key]}


def ask(question):
    """Ask one question and keep asking until the answer is valid.
    Raises NoResponse if the user stops answering."""
    while True:
        print(question)
        print("  1. Yes   2. No   3. I don't know")
        choice = timed_input("> ").strip()
        if choice in CHOICES:
            return CHOICES[choice]
        print("Please enter 1, 2 or 3.\n")


def run_questionnaire(key):
    """Ask every question in a set and return the answers.
    If the user stops answering, the remaining answers become UNKNOWN."""
    ans = {}
    timed_out = False
    for field, txt in QUESTIONS[key]:
        if timed_out:
            ans[field] = "UNKNOWN"
            continue
        try:
            ans[field] = ask(txt)
            log_event(f"Q: {txt} -> {ans[field]}")
        except NoResponse:
            timed_out = True
            ans[field] = "UNKNOWN"
            log_event("User stopped answering (timeout)")
    if timed_out:
        ans["_timed_out"] = True
    return ans


def run_medical():
    print("Is this for you or someone else?")
    print("  1. Me   2. Someone else")
    try:
        who = timed_input("> ").strip()
    except NoResponse:
        ans = all_unknown("MEDICAL_OTHER")
        ans["_timed_out"] = True
        return ans
    if who.lower() in ("1", "me"):
        return run_questionnaire("MEDICAL_SELF")
    else:
        return run_questionnaire("MEDICAL_OTHER")


def run_police():
    print("What is happening?")
    print("  1. Burglary   2. Harassment")
    try:
        kind = timed_input("> ").strip()
    except NoResponse:
        ans = all_unknown("HARASSMENT")
        ans["_timed_out"] = True
        return ans
    if kind == "1":
        return run_questionnaire("BURGLARY")
    else:
        return run_questionnaire("HARASSMENT")


def run_fire():
    ans = run_questionnaire("FIRE")
    if ans.get("_timed_out"):
        return ans
    if ans["inside"] == "NO":
        ans.update(run_questionnaire("FIRE_OUTSIDE"))
    else:                                    # YES or UNKNOWN, so assume indoors
        ans.update(run_questionnaire("FIRE_INSIDE"))
    return ans


# ---------------------------------------------- PROFILE + DATABASE ---------------------------------------------------
BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]


def ask_txt(prompt):
    """Ask for text and don't accept an empty answer."""
    while True:
        value = input(prompt).strip()
        if value:
            return value
        print("This can't be empty. Type 'None' if it doesn't apply.")


def ask_no(prompt):
    """Ask for a 10-digit Indian mobile number."""
    while True:
        number = input(prompt).strip()
        if re.fullmatch(r"[6-9]\d{9}", number):
            return number
        print("Enter a valid 10-digit INDIAN mobile number.")


def ask_blood_group():
    while True:
        bg = input("Blood group (A+, A-, B+, B-, AB+, AB-, O+, O-): ").strip().upper()
        if bg in BLOOD_GROUPS:
            return bg
        print("Invalid blood group.")


def ask_contacts():
    """Collect 4 to 10 emergency contacts."""
    contacts = []
    while len(contacts) < 10:
        print(f"\nContact {len(contacts) + 1}")
        c_name = ask_txt("  Name: ")
        c_number = ask_no("  Number: ")
        contacts.append((c_name, c_number))
        if len(contacts) >= 4:
            more = input("Add another contact? (y/n): ").strip().lower()
            if more != "y":
                break
    return contacts


def setup_profile():
    print("First-time setup. Your details are stored only on this device.\n")
    profile = {
        "name":        ask_txt("Name: "),
        "gender":      ask_txt("Gender: "),
        "address":     ask_txt("Address: "),
        "mobile":      ask_no("Your mobile number: "),
        "blood_group": ask_blood_group(),
        "allergies":   ask_txt("Allergies (or None): "),
        "health":      ask_txt("Health details/conditions/medicines (or None): "),
    }
    profile["contacts"] = ask_contacts()
    return profile


DB_FILE = "emergencyx.db"


def create_tables():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY, name TEXT, gender TEXT, address TEXT,
        mobile TEXT, blood_group TEXT, allergies TEXT, health TEXT)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS contacts (
        id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, number TEXT)""")
    conn.commit()
    conn.close()


def save_profile(p):
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (name, gender, address, mobile, blood_group, allergies, health) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (p["name"], p["gender"], p["address"], p["mobile"],
         p["blood_group"], p["allergies"], p["health"]))
    user_id = cur.lastrowid
    for c_name, c_number in p["contacts"]:
        cur.execute("INSERT INTO contacts (user_id, name, number) VALUES (?, ?, ?)",
                    (user_id, c_name, c_number))
    conn.commit()
    conn.close()


def get_profile():
    """Return the saved profile as a dict, or None if there isn't one."""
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("SELECT id, name, gender, address, mobile, blood_group, allergies, health FROM users LIMIT 1")
    row = cur.fetchone()
    if row is None:
        conn.close()
        return None
    cur.execute("SELECT name, number FROM contacts WHERE user_id = ?", (row[0],))
    contacts = cur.fetchall()
    conn.close()
    return {"name": row[1], "gender": row[2], "address": row[3], "mobile": row[4],
            "blood_group": row[5], "allergies": row[6], "health": row[7],
            "contacts": contacts}


# ---------------------------------------------- MAIN PROGRAM ---------------------------------------------------------
def main():
    create_tables()
    user = get_profile()
    if user is None:
        user = setup_profile()
        save_profile(user)

    print(f"Hello {user['name']}!\n")

    print("CLICK ON THE TYPE OF EMERGENCY:")
    print("  1. Medical")
    print("  2. Police")
    print("  3. Fire")

    try:
        x = timed_input("> ").strip().lower()
    except NoResponse:
        x = ""
        print("No emergency type selected.")

    emergency_type = {"1": "medical", "medical": "medical",
                      "2": "police",  "police": "police",
                      "3": "fire",    "fire": "fire"}.get(x)

    if emergency_type is None:
        print("Invalid choice.")
        return

    # ---- Emergency starts: get location NOW ----
    loc = get_current_location(fallback=user["address"])
    link = maps_link(loc)
    print(f"\nDetected location (approximate): {loc}\nMap: {link}")

    emergency = {"type": emergency_type, "name": user["name"],
                 "location": loc, "maps_link": link}

    # ---- STAGE 1: first alert + call go out immediately ----
    msg = first_alert_msg(user, emergency_type, loc, link)
    send_alert(user, msg)
    call_contacts(user, emergency_type)                  # <-- NEW: preset call

    # ---- let the user correct the location (10 seconds) ----
    try:
        fixed = timed_input("Wrong location? Type the correct one, "
                            "or press Enter to keep it: ", timeout=10).strip()
    except NoResponse:
        fixed = ""
    if fixed:
        loc = fixed
        link = maps_link(loc)
        emergency["location"] = loc
        emergency["maps_link"] = link
        send_alert(user, "LOCATION UPDATE for " + user["name"] +
                   ": " + loc + " Map: " + link)

    ask_recording(emergency)           # optional, user chooses
    show_nearby(loc, emergency_type)   # hospitals / police / fire

    if emergency_type == "medical":
        ans = run_medical()
    elif emergency_type == "police":
        ans = run_police()
    else:
        ans = run_fire()

    emergency["answers"] = ans
    log_event(f"Final answers: {ans}")

    print("\nYour answers:", ans)

    # ---- STAGE 2: second alert, built from the answers ----
    places = nearby_places(loc, kind_for_emergency(emergency_type))
    nearest = places[0] if places else None
    msg2 = second_alert_msg(user, emergency_type.upper(), loc,
                            ans, link, nearest)
    send_alert(user, msg2)
    log_event(f"Second alert sent: {msg2}")


if __name__ == "__main__":
    main()