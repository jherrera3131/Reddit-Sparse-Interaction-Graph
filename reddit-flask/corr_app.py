#corr_app.py
from flask import Flask, request, jsonify
from run_correlation import SUBS, POSTS_PER_SUB, main as run_once

app = Flask(__name__)

#?subs=depression,Anxiety&per_sub=40
#Pass those into a refactored function
#Return the JSON summary + a presigned link for the CSV
@app.get("/run")
def run():
    ...
    return jsonify(summary)

if __name__ == "__main__":
    app.run(port=5055, debug=True)
