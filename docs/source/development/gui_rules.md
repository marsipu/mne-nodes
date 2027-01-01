# Rules for dialogs and Qt objects

Follow these rules when you change the GUI. They also apply to AI assistants, whose
general instructions are in `AGENTS.md` in the repository root. See
[Widgets, references, and lifetime](widgets.md) for the shared widgets and styling.

## Dialogs

- Do not open dialogs with a parent inside the node graph, where they would be
  drawn into the canvas. Use `dialog_parent(widget)`, `SimpleDialog` or the
  helpers in `gui/dialogs/user_interaction.py`, which choose a suitable parent.
- Open menus from widgets which can be inside a node with such a parent, too, and at
  `screen_position(widget, position)`. `mapToGlobal` is wrong in a zoomed or scrolled
  node graph.
- Open dialogs with `open()` if they must be finished before continuing, e.g.
  settings, imports and errors, and with `show()` if the main window stays
  usable next to them, e.g. the parameters of a compact node. Use `exec()` only
  if the code needs the answer right away.
- Derive new dialogs from `BaseDialog` (`gui/base_dialog.py`) or
  `SimpleDialog`, not from `QDialog`. It adds a **Close** button below the contents
  on macOS, where dialogs opened with `open()` have no title bar, and none elsewhere.
  Call `add_close_button(layout)` to place it elsewhere. Set `close_button = False`
  only if the dialog has a **Cancel** button. Never create Close buttons in another
  way than with `add_close_button`. Only dialogs of running work (`run_dialogs.py`)
  turn their **Cancel** button into **Close** on all platforms.
- Set each thing in one place. Other dialogs that need it link there with
  `LinkLabel` (`gui/widgets/misc_widgets.py`) instead of repeating its widgets.
  Open the linked dialog with the linking dialog as its parent: on macOS, a second
  dialog of the main window would wait until the first is closed. Refresh the
  linking dialog when the linked one is closed.

## Buttons and sizes

- Do not stretch buttons over the width of a widget. Keep their natural size with an
  alignment or a stretch in their row: actions of a dialog at the right, buttons
  belonging to a field or list at the left.
- Never size dialogs by a share of the screen. They open at the size of their
  contents, limited by a number of characters and lines, so they look the same on all
  screens they fit on. `BaseDialog` does this when it is first shown, and places the
  dialog so that Qt keeps its size on displays with different scaling. Call
  `self.resize(fit_to_window(self))` (`gui/gui_utils.py`) in other dialogs, with
  `preferred` if the contents can use any space, e.g. lists.
- Limit docks to a share of the main window with `fit_to_window`, too. Declare
  preferred sizes through `sizeHint` instead of fixed minimums.
- The main window keeps the size and position chosen by the user, see `ScreenPlacement`
  (`gui/screen_placement.py`). Take sizes and positions from the screen a window is on,
  not from the primary one, as displays can differ in size and scaling.

## Lifetime of Qt objects

Keep Qt object lifetimes explicit. Mistakes crash with a segmentation fault, often
much later and in an unrelated test.

- Give each widget a Qt parent, or keep a Python reference for as long as Qt
  uses it. Never let a parent be referenced only by a Python attribute of its
  own child: deleting the child then deletes the parent, which deletes the
  child again.
- Delete Qt objects with `deleteLater()`, not from within their own signal
  handlers or destructors.
- Stop threads and workers before their signal objects are deleted, and
  timers that start work when their window closes; they must not emit or
  start work afterwards.
