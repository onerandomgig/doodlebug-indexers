from flask import Flask


def create_app() -> Flask:
    app = Flask(__name__)

    from backoffice import reports

    app.register_blueprint(reports.bp)

    @app.route("/ping")
    def ping():
        return "pong"

    return app
