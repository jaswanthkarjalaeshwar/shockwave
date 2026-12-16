from flask import Flask, jsonify, request

from services.core import create_user
from services.core.users import get_user as fetch_user

app = Flask(__name__)


@app.route("/api/users", methods=["POST"])
def post_user():
    body = request.get_json()
    user = create_user(body["name"], body["email"])
    return jsonify({"id": user.id})


@app.get("/api/users/<int:uid>")
def show_user(uid):
    return jsonify({"name": fetch_user(uid).name})


if __name__ == "__main__":
    app.run()
