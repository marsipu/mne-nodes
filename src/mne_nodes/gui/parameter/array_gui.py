"""Array parameter GUI."""

from typing import Any

import numpy as np
from qtpy.QtCore import QAbstractTableModel, Qt
from qtpy.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from mne_nodes.gui.gui_theme import set_style_property

from .param import LineEdit, Param, icon_button
from .utils import eval_param

# Larger arrays are only shown in the table.
_MAX_SHOWN = 20
_TABLE_HEIGHT = 180


class _ArraySliceModel(QAbstractTableModel):
    """Table model for displaying and editing a 2D numpy array slice.

    Parameters
    ----------
    data : numpy.ndarray | None
        A 2D array to display. If *None* an empty (0×0) array is used.
        1D arrays are reshaped to a single column.
    """

    def __init__(self, data=None, **kwargs):
        super().__init__(**kwargs)
        self._data = self._coerce(data)

    @staticmethod
    def _coerce(data):
        if data is None:
            return np.empty((0, 0))
        arr = np.asarray(data)
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        elif arr.ndim == 0:
            arr = arr.reshape(1, 1)
        return arr

    def replace_data(self, data):
        """Replace displayed slice without creating a new model."""
        self.beginResetModel()
        self._data = self._coerce(data)
        self.endResetModel()

    def rowCount(self, parent=None):
        """Return the number of rows."""
        return self._data.shape[0]

    def columnCount(self, parent=None):
        """Return the number of columns."""
        return self._data.shape[1] if self._data.ndim >= 2 else 1

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        """Return data for a given index."""
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return str(self._data[index.row(), index.column()])
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        """Edit a cell value."""
        if role == Qt.ItemDataRole.EditRole:
            try:
                self._data[index.row(), index.column()] = float(value)
                self.dataChanged.emit(index, index, [role])
                return True
            except (ValueError, TypeError):
                return False
        return False

    def flags(self, index):
        """All cells are editable."""
        return super().flags(index) | Qt.ItemFlag.ItemIsEditable

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        """Return numeric axis labels."""
        if role == Qt.ItemDataRole.DisplayRole:
            return str(section)
        return None


class ArrayGui(Param):
    """Parameter GUI for numpy arrays of up to 10 dimensions.

    The field takes any NumPy expression (``np`` is available in the evaluation
    namespace) or a list of numbers. A button shows an editable
    :class:`~qtpy.QtWidgets.QTableView` below it with the 2-D slice selected by the
    :class:`~qtpy.QtWidgets.QSpinBox` widgets, one per extra dimension beyond the
    last two. Only the currently-visible cells are queried by Qt, so even arrays like
    300×20 000×5 000 remain responsive.

    Parameters
    ----------
    dtype : numpy dtype or type or None
        NumPy dtype to use for array values. If ``None``, preserve the input
        dtype.
    **kwargs
        Additional keyword arguments passed to :class:`Param`.
    """

    data_type = np.ndarray
    max_dimensions = 10

    def __init__(self, dtype: Any = None, **kwargs: Any):
        # Param.__init__ loads persisted data, including the expression cache.
        self._param_exp: str | None = None
        # Whether the assigned value is the result of the expression
        self._keep_expression = False
        self.dtype = np.dtype(dtype) if dtype is not None else None
        super().__init__(**kwargs)

        # ── expression ─────────────────────────────────────────────────────
        self._expr_edit = LineEdit()
        self._expr_edit.editingFinished.connect(self._on_expr_changed)
        # The text for the current value, to tell when the user changed it
        self._shown_text = ""
        self._table_button = icon_button("table", "Show or hide the table")
        self._table_button.setCheckable(True)
        self._table_button.toggled.connect(self._show_table)

        # ── table ──────────────────────────────────────────────────────────
        self._table_widget = QWidget()
        table_outer = QVBoxLayout()
        table_outer.setContentsMargins(0, 0, 0, 0)

        # Row of spinboxes for extra dimensions
        self._spinbox_row = QWidget()
        self._spinbox_layout = QHBoxLayout()
        self._spinbox_layout.setContentsMargins(0, 0, 0, 0)
        self._spinbox_row.setLayout(self._spinbox_layout)
        self._spinboxes: list[QSpinBox] = []
        table_outer.addWidget(self._spinbox_row)

        # Table view (lazy – only renders visible cells)
        self._table_model = _ArraySliceModel()
        self._table_model.dataChanged.connect(self._on_table_data_changed)
        self._table_view = QTableView()
        self._table_view.setModel(self._table_model)
        table_outer.addWidget(self._table_view)
        self._table_widget.setLayout(table_outer)
        self._table_view.setMaximumHeight(_TABLE_HEIGHT)
        self._table_widget.hide()

        # ── parameter expression cache ───────────────────────────────────
        self._display_arr: np.ndarray | None = None

        # ── overall layout ─────────────────────────────────────────────────
        outer = QVBoxLayout()
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self._expr_edit)
        row.addWidget(self._table_button)
        outer.addLayout(row)
        outer.addWidget(self._table_widget)
        self.init_ui(outer)

    @staticmethod
    def _validate_dimensions(value: np.ndarray) -> np.ndarray:
        arr = value
        if arr.ndim > ArrayGui.max_dimensions:
            raise ValueError(
                f"ArrayGui supports at most {ArrayGui.max_dimensions} dimensions; "
                f"got {arr.ndim}."
            )
        return arr

    def _convert_array(self, value) -> np.ndarray:
        """Convert *value* to the configured NumPy dtype."""
        return self._validate_dimensions(np.asarray(value, dtype=self.dtype))

    def _show_table(self, visible: bool) -> None:
        """Show or hide the table below the field."""
        self.sizeChanging.emit(True)
        self._table_widget.setVisible(visible)
        self.sizeChanging.emit(False)

    # ── expression ─────────────────────────────────────────────────────────

    def _on_expr_changed(self):
        text = self._expr_edit.text().strip()
        if text == self._shown_text:
            return
        result = eval_param(
            text if "," not in text or text[0] in "[(n" else f"[{text}]"
        )
        try:
            if result is None:
                raise ValueError(text)
            array = self._convert_array(np.atleast_1d(result))
            if array.dtype == object:
                raise TypeError(text)
        except (TypeError, ValueError):
            set_style_property(self._expr_edit, "invalid", True)
            return
        self._param_exp = text
        self._keep_expression = True
        try:
            self.value = array
        finally:
            self._keep_expression = False

    def _value_text(self, arr: np.ndarray) -> str:
        """Return the text for a value, empty for large arrays."""
        if self._param_exp is not None:
            return self._param_exp
        return str(arr.tolist()) if arr.size <= _MAX_SHOWN else ""

    # ── table mode helpers ─────────────────────────────────────────────────

    def _clear_spinboxes(self):
        for sb in self._spinboxes:
            self._spinbox_layout.removeWidget(sb)
            sb.deleteLater()
        self._spinboxes.clear()
        # remove labels too
        while self._spinbox_layout.count():
            item = self._spinbox_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _build_spinboxes(self, arr: np.ndarray):
        """Create one QSpinBox per extra dimension (ndim > 2)."""
        self._clear_spinboxes()
        n_extra = max(0, arr.ndim - 2)
        if n_extra == 0 or any(size == 0 for size in arr.shape[:n_extra]):
            self._spinbox_row.setVisible(False)
            return
        self._spinbox_row.setVisible(True)
        for dim in range(n_extra):
            label = QLabel(f"Dim {dim}:")
            self._spinbox_layout.addWidget(label)
            sb = QSpinBox()
            sb.setMinimum(0)
            sb.setMaximum(arr.shape[dim] - 1)
            sb.setToolTip(f"Axis {dim}, size {arr.shape[dim]}")
            sb.valueChanged.connect(self._on_spinbox_changed)
            self._spinbox_layout.addWidget(sb)
            self._spinboxes.append(sb)
        self._spinbox_layout.addStretch()

    def _current_slice(self, arr: np.ndarray) -> np.ndarray:
        """Return the 2-D slice selected by the current spinbox values."""
        n_extra = max(0, arr.ndim - 2)
        if any(size == 0 for size in arr.shape[:n_extra]):
            return np.empty((0, 0), dtype=arr.dtype)
        idx = tuple(sb.value() for sb in self._spinboxes)
        if idx:
            sliced = arr[idx]
        else:
            sliced = arr
        if sliced.ndim == 1:
            sliced = sliced.reshape(-1, 1)
        return sliced

    def _on_spinbox_changed(self):
        if self._display_arr is not None:
            slc = self._current_slice(self._display_arr)
            self._table_model.replace_data(slc)

    def _on_table_data_changed(self, *_):
        """Persist table edits and invalidate any expression cache."""
        if self._value is not None:
            self._param_exp = None
            self.value = np.array(self._value, copy=True)

    def _refresh_table(self, arr: np.ndarray):
        """Rebuild spinboxes and refresh the table for *arr*."""
        self._build_spinboxes(arr)
        slc = self._current_slice(arr)
        self._table_model.replace_data(slc)

    # ── Param interface ─────────────────────────────────────────────────────

    def _set_widget_value(self, value):
        arr = self._convert_array(value)
        self._display_arr = arr
        # Update table
        self._refresh_table(arr)
        # Update the expression
        self._shown_text = self._value_text(arr)
        self._expr_edit.setText(self._shown_text)
        self._expr_edit.setCursorPosition(0)
        self._expr_edit.setPlaceholderText(f"array {arr.shape}")
        self._expr_edit.setToolTip(
            f"Shape: {arr.shape}\nEnter numbers like 0.1, 0.2 or a NumPy expression "
            "like np.arange(0, 1, 0.1)."
        )
        set_style_property(self._expr_edit, "invalid", False)

    def _get_widget_value(self):
        return self._value

    @property
    def value(self):
        """Return the current array value."""
        return super().value

    @value.setter
    def value(self, new_value):
        """Set the array value, evaluating string expressions via ``eval_param``."""
        if isinstance(new_value, str):
            self._param_exp = new_value
            new_value = eval_param(new_value)
            if not isinstance(new_value, np.ndarray):
                new_value = None
        elif new_value is not self._value and not self._keep_expression:
            self._param_exp = None
        if new_value is not None:
            new_value = self._convert_array(new_value)
        if new_value is None and not self.none_select:
            new_value = np.empty((0, 0))
        Param.value.fset(self, new_value)

    # ── expression persistence ──────────────────────────────────────────

    def _load_from_data(self, name):
        real_value = super()._load_from_data(name)
        if isinstance(real_value, np.ndarray):
            real_value = self._convert_array(real_value)
        exp_name = name + "_exp"
        if self.is_key(exp_name):
            # Expression metadata is a string, not an array parameter value.
            # Temporarily use its actual type so Param does not substitute the
            # ndarray default during validation.
            data_type = self.data_type
            try:
                self.data_type = str
                self._param_exp = super()._load_from_data(exp_name)
            finally:
                self.data_type = data_type
        return real_value

    def _save_to_data(self, name, value):
        super()._save_to_data(name, value)
        exp_name = name + "_exp"
        exp_value = self._param_exp if self._param_exp is not None else str(value)
        super()._save_to_data(exp_name, exp_value)
