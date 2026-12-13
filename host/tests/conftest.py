import tkinter as tk

import pytest


@pytest.fixture(scope="session")
def tk_display():
    try:
        display = tk.Tk()
    except tk.TclError as error:
        pytest.skip(f"Tk display unavailable: {error}")
    display.withdraw()
    yield display
    display.destroy()
