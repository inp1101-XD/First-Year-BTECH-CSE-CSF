import os
import threading
from datetime import datetime
from xml.sax.saxutils import escape

REAL_CALLS = False

# ---- Twilio details: set them as environment variables ----
TWILIO_SID = os.environ.get("TWILIO_SID", "AC0xxxx")        # your Twilio SID
TWILIO_TOKEN = os.environ.get("TWILIO_TOKEN", "277xxxx")    # your Twilio token
TWILIO_NUMBER = os.environ.get("TWILIO_NUMBER", "+17xxxx")  # your Twilio number

SAY_IF_YES = {
    "bleeding":         "bleeding heavily",
    "danger":           "immediate danger present",
    "hurt":             "user is hurt",
    "weapon":           "a weapon is involved",
    "harasser_near":    "harasser is near or following user",
    "injury":           "user is injured or burned",
    "people_trapped":   "other people trapped or in danger",
    "fire_spreading":   "fire is spreading quickly",
    "building_vehicle": "fire is on/near buildings or vehicles",
}


SAY_IF_NO = {
    "breathing":   "NOT breathing normally",
    "conscious":   "NOT conscious",
    "move":        "cannot move safely",
    "safe":        "user is NOT safe",
    "go_safe_loc": "cannot reach a safe room or exit",
    "safe_place":  "cannot reach a safe, crowded place",
    "near_exit":   "cannot reach a safe exit",
}


SAY_IF_UNKNOWN = {
    "breathing":      "breathing status unknown",
    "conscious":      "consciousness unknown",
    "bleeding":       "unknown if bleeding heavily",
    "move":           "unknown if able to move",
    "danger":         "unknown if danger is present",
    "safe":           "user's safety unknown",
    "hurt":           "unknown if user is hurt",
    "weapon":         "unknown if a weapon is involved",
    "people_trapped": "unknown if others are trapped",
}

# "inside" means different things in different emergencies
INSIDE_IF_YES = {
    "POLICE": "intruder is still inside",
    "FIRE":   "user is inside a building",
}


def first_alert_msg(user, kind, location, link=None):
    message = (user["name"] + " needs immediate " + kind.lower() +
               " assistance. Current location: " + location)
    if link:
        message = message + " Map: " + link
    return message


def send_alert(user, msg):
    for name, number in user["contacts"]:
        print("[ALERT : " + name + " - " + number + "] " + msg)


def _place_call(name, number, spoken):
    try:
        from twilio.rest import Client
        client = Client(TWILIO_SID, TWILIO_TOKEN)
        client.calls.create(
            to="+91" + number,
            from_=TWILIO_NUMBER,
            url="https://raw.githubusercontent.com/inp1101-XD/lol2/refs/heads/main/minipro.xml")
        print("[CALL placed -> " + name + " " + number + "]")
    except Exception as e:
        print("[CALL failed -> " + name + ": " + str(e) + "]")


def call_contacts(user, kind):
    spoken = ("This is an automated emergency alert. " + user["name"] +
              " needs immediate " + kind.lower() +
              " assistance. Please check your messages for the location.")
    threads = []
    for name, number in user["contacts"]:
        if REAL_CALLS:
            t = threading.Thread(target=_place_call,
                                 args=(name, number, spoken))
            t.start()
            threads.append(t)
        else:
            print("[CALL simulated -> " + name + " " + number + "] " + spoken)
    for t in threads:          # wait so the calls aren't cut off when the script ends
        t.join(timeout=5)


def key_findings(ans, kind):
    findings = []
    for key, value in ans.items():
        if key == "inside":
            if value == "YES":
                findings.append(INSIDE_IF_YES.get(kind, "inside a building"))
        elif value == "YES" and key in SAY_IF_YES:
            findings.append(SAY_IF_YES[key])
        elif value == "NO" and key in SAY_IF_NO:
            findings.append(SAY_IF_NO[key])
        elif value == "UNKNOWN" and key in SAY_IF_UNKNOWN:
            findings.append(SAY_IF_UNKNOWN[key])
    return findings


def second_alert_msg(user, kind, location, ans, link=None, nearby=None):
    findings = key_findings(ans, kind)
    title = kind.lower().capitalize()

    if "conscious" in ans:
        start = title + " emergency reported by " + user["name"] + " for another person."
    else:
        start = title + " emergency involving " + user["name"] + "."

    if findings:
        details = "Details: " + ", ".join(findings) + "."
    else:
        details = "No details available."

    message = start + " " + details + " Immediate assistance required. Location: " + location

    if link:
        message = message + " Map: " + link
    if nearby:
        message = message + " Nearest help: " + nearby

    if ans.get("_timed_out"):
        message = message + " Note: user stopped responding, information may be incomplete."

    time_text = datetime.now().strftime("%d %b %Y, %H:%M")
    return message + " (Sent " + time_text + ")"


def build_report(user, kind, location, ans, link=None):
    # Step 1 only. You will add Name, Location, Map, Priority and findings.
    lines = ["EMERGENCY REPORT", ""]
    lines.append("Type: " + kind.lower().capitalize())
    return "\n".join(lines)