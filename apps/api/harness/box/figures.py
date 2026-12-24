"""How matplotlib draws inside the box: as files. A figure that was drawn and
never saved, or only "shown", is saved when the program ends well. A chart with
nothing in it is an error, so that nobody takes an empty frame for a result."""

import atexit
import sys

from matplotlib.backends.backend_agg import FigureCanvasAgg


def _empty(figure) -> bool:
    axes = figure.axes
    return bool(axes) and not figure.texts and not any(
        a.has_data() or a.texts or a.tables or a.images or a.artists for a in axes
    )


class FigureCanvas(FigureCanvasAgg):
    def print_figure(self, *args, **options):
        if _empty(self.figure):
            raise RuntimeError("Nothing is drawn in this figure: its axes are empty. Plot the data before you save it.")
        self.figure._saved_once = True
        return super().print_figure(*args, **options)


def show(*_args, **_options) -> None:
    import matplotlib.pyplot as plt

    for number in plt.get_fignums():
        figure = plt.figure(number)
        if figure.axes and not _empty(figure) and not getattr(figure, "_saved_once", False):
            name = f"figure-{number}.png"
            figure.savefig(name, dpi=160, bbox_inches="tight")
            print(f"Saved the open figure as {name}")


@atexit.register
def _at_the_end() -> None:
    # After a crash a half drawn figure would only mislead.
    if getattr(sys, "last_value", None) is None:
        show()
