import os

import requests


def nightly_report():
    url = os.environ["REPORT_URL"]
    rows = "SELECT id, email FROM users WHERE active = 1"
    return requests.post(url + "/api/users", data=rows)
