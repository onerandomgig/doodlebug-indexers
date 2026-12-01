import sqlite3

from flask import Blueprint

bp = Blueprint("reports", __name__, url_prefix="/reports")


@bp.route("/daily", methods=["GET", "POST"])
def daily():
    db = sqlite3.connect("shop.db")
    return db.execute("SELECT count(*) FROM shop_orders").fetchone()


def by_city(city):
    return city


bp.add_url_rule("/city/<city>", view_func=by_city)
