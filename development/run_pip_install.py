import sys

from qtpy.QtWidgets import QApplication

from mne_nodes.backend.package_utils import install_pip_packages

app = QApplication(sys.argv)
install_pip_packages(["numpy", "scipy"], parent=None)

install_pip_packages(["git+https://github.com/marsipu/mne-nodes"], parent=None)
