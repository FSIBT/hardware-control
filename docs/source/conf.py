"""Configuration of Sphinx, see https://www.sphinx-doc.org/en/master/usage/configuration.html."""

import os
import sys
from importlib.metadata import version as get_version

sys.path.insert(0, os.path.abspath("../../src"))
sys.path.insert(0, os.path.abspath("_ext"))

project = "Hardware Control"
author = "Arun Persaud, Grant Giesbrecht, Timo Bauer"
copyright = "2019, The Regents of the University of California through Lawrence Berkeley National Laboratory (subject to receipt of any required approvals from the U.S. Dept. of Energy). All rights reserved"
release = get_version("hardware-control")
version = ".".join(release.split(".")[:2])

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "myst_parser",
    "sphinx_copybutton",
    "sphinx_design",
    "driver_tables",  # in _ext
]

# in the order of the source code, where related functions are together
autodoc_member_order = "bysource"

myst_enable_extensions = ["attrs_inline", "colon_fence", "deflist"]
# links to a heading, such as page.md#a-heading
myst_heading_anchors = 3

# copy only the commands
copybutton_prompt_text = r">>> |\.\.\. |\$ "
copybutton_prompt_is_regexp = True

html_theme = "pydata_sphinx_theme"
html_title = "Hardware Control"
html_static_path = ["_static"]
html_css_files = ["hc.css"]
html_js_files = ["hc-search.js"]
html_theme_options = {
    "logo": {"text": "Hardware Control"},
    "icon_links": [
        {
            "name": "GitHub",
            "url": "https://github.com/FSIBT/hardware-control",
            "icon": "fa-brands fa-github",
        },
        {
            "name": "PyPI",
            "url": "https://pypi.org/project/hardware-control",
            "icon": "fa-brands fa-python",
        },
    ],
    "use_edit_page_button": True,
    "header_links_before_dropdown": 6,
    "show_toc_level": 2,
    "footer_start": ["copyright"],
    "footer_end": ["theme-version"],
}
html_context = {
    "github_user": "FSIBT",
    "github_repo": "hardware-control",
    "github_version": "main",
    "doc_path": "docs/source",
}
# the landing page has no list of pages at the side
html_sidebars = {"index": []}
