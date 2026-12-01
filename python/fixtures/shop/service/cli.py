"""The shop's command line: Typer for the new commands, Click for the old ones."""
import click
import typer

from sqlalchemy.orm import Session

from service.db import add_item, list_items

app = typer.Typer()


@app.command()
def reindex_items():
    """Rebuild the search index of items."""
    list_items(Session())


@app.command("export")
def export_items(path: str):
    list_items(Session())


@click.group()
def legacy():
    pass


@legacy.command()
def purge_carts():
    add_item(Session(), "placeholder")
