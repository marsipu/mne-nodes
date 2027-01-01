# Widgets, references, and lifetime

This page is about the widgets inside mne-nodes. Plugins and other applications use those in
[`mne_nodes.widgets`](developer_widgets.md), whose interface must stay compatible.

## Model-backed Base widgets

`gui.widgets.base.Base` combines a model, a view, and value-oriented signals:
`currentChanged`, `selectionChanged`, and `dataChanged`.
Specialized list, dictionary, tree, and table widgets reuse this structure.

Models can retain the original mutable data rather than copying it.
For example, `BaseListModel(data=items)` stores the supplied list as
`_data`; editing its rows changes that same list. This is intentional.

```python
from mne_nodes.gui.widgets.list_widgets import SimpleList

items = ["first", "second"]
widget = SimpleList(data=items)
items.append("third")
widget.content_changed()
```

Use `content_changed()` to notify the view after an external in-place change.
Use `replace_data(new_data)` when switching the model to a different object.
Replacing a caller's variable alone does not update the model's reference.
These methods refresh the model/view; they do not automatically save a pipeline.
Connect signals to the owning service when persistence is required.

## Parameter widgets

`gui.parameter.Param` binds a value to a dictionary, Settings, or Controller.
Controller-backed widgets require a `function_name`; use the actual node name,
including its disambiguating suffix, so duplicate nodes keep separate parameters.

Set `value` or call `set_param()` to refresh the GUI, persist through the
data source, and emit `paramChanged`. Subclasses provide the widget-specific
get/set hooks and `data_type`. Reuse the base None-selection behavior rather
than adding a competing checkbox implementation.

Widgets that can show `None` themselves set `inline_none = True`. With
`none_select`, they get no None-checkbox; instead they implement
`_set_widget_none()`, return `None` from `_get_widget_value()` for an empty
field, and add `clear_button()` to their row. The base class shows that button
only while there is a value. Number fields use `OptionalSpinBox` or
`OptionalDoubleSpinBox` from `gui/widgets/optional_spinbox.py`, which have a
real None state, show the gray "None" placeholder and bring back their last
value with the arrows. Value previews show `None` with `show_preview(label,
None)`; call `restore_value()` before an editor changes the value in place.
Keep the checkbox where an empty field is a value of its own, like an empty
string, or where `None` for the whole parameter differs from `None` in its
elements, like the pair of `DualTupleGui`.

## Styling

mne-nodes always uses Qt's Fusion style and draws everything else itself, so
it looks the same on every system. `gui.gui_theme` holds one set of color
tokens per theme (`window`, `surface`, `border`, `accent`, `node`, `port`, ...).
`set_app_theme()` builds the palette and the application stylesheet from them.
Users can override single tokens with the `theme_colors` setting.

The palette applies to the whole application, so windows of other packages, such
as the coregistration of MNE-Python, also follow the light or dark theme. The
stylesheet and the font are only for windows of mne-nodes:

- Give dialogs a parent. They inherit the stylesheet from it, also in plugins.
- Call `theme_window(widget)` for a window that has no parent. Widgets embedded
  in the node graph get it from `NodeProxyWidget`.
- Open windows of other packages without a parent. They then keep their own
  stylesheet and get the font of the system.
- The fonts, Source Sans 3 and Source Code Pro, are shipped in `resources/fonts`,
  so mne-nodes looks the same on every platform. For other sizes than that of the settings, use
  `app_font(size, bold)`, or `code_font(size)` for code, instead of `QFont`. They
  also even out that macOS draws the same point size smaller.

- Do not set stylesheets on single widgets. Give the widget an object name the
  stylesheet already styles, e.g. `sectionTitle`, `mutedLabel`, `errorLabel`,
  `warningBanner` or `countBadge`, or add a rule to `_STYLESHEET`.
- Show states with dynamic properties, which the stylesheet styles:
  `set_style_property(widget, "invalid", True)` for invalid input, `changed`
  for modified parameter rows, `primary` and `attention` for buttons.
- Painted items, such as nodes, ports and pipes, read colors with
  `theme_color(token, alpha)` and repaint in `apply_theme()`.
- Colors of data types come from `gui.colors.datatype_color()`. Users can change
  them per group of data types under **Settings > Appearance**.
- Take icons from `gui.icons.icon(name)`, by meaning such as `"save"` or
  `"delete"`. Add new meanings to `ICONS` there, from the Material Design Icons
  (`mdi6.*`) of qtawesome, so all icons come from one set. Prefer icon buttons
  with a tooltip to text buttons in toolbars and node headers; keep text for
  dialog buttons such as **Cancel**, and do not add icons to checkable menu
  entries, where they would replace the check mark. Icons are as high as a line
  of text, also with larger fonts; use `icon_size(scale, font)` for larger ones,
  e.g. in node headers.
- Number fields keep the width of their value range: build their row with
  `number_row()` instead of stretching them to the width of the node.

See [Rules for dialogs and Qt objects](gui_rules.md) for dialogs and buttons.

Model-backed widgets put their buttons into an `ItemToolBar` below or above the
view and pass it to `build_layout(toolbar=...)`. Parameter widgets that edit
their value in a dialog show it with `value_preview()` and open the dialog with
`icon_button()`. `align_titles(guis)` gives parameter widgets in one column the
same title width. In nodes, they should be narrow: use `LineEdit` instead of `QLineEdit`,
and show and hide larger editors with a button. Emit `sizeChanging(True)` before and
`sizeChanging(False)` after such a change, so that the node adapts its size.

## Registry and Qt ownership

Find shared widgets through the application-scoped registry:

```python
from mne_nodes.gui.widget_registry import get_widget, widget_registry

main_window = get_widget("main_window")
widget_registry().register("my_dialog", dialog, retain=True)
widget_registry().unregister("my_dialog", dialog)
```

Lookups can return `None` before GUI initialization or after cleanup.
Registration uses weak references by default; `retain=True` keeps a
parentless widget's Python wrapper alive. Qt destruction removes entries.
Closing a widget is not necessarily destruction: unregister it on close when
it must no longer be discoverable. Pass the widget to `unregister` so an old
instance cannot remove its replacement.
The Controller's typed `viewer` accessor returns `None` when unavailable;
`main_window` raises `RuntimeError`. The registry module does not import
the main window or viewer.

Parent widgets where appropriate and keep workers/manual windows alive until
their operations finish. Do not restore the former package-global widget map.
See [Contributing](contributing.md) for isolated GUI tests.
