Installation
============

Hardware Control needs Python 3.12 or newer. We recommend `uv <https://docs.astral.sh/uv/>`_:
it is fast, installs Python too if needed, and keeps the packages of each project apart.
See `how to install uv <https://docs.astral.sh/uv/getting-started/installation/>`_.

A project for your experiment
-----------------------------

.. code-block:: console

   $ uv init my-experiment
   $ cd my-experiment
   $ uv add hardware-control

Save your program in this folder and start it with:

.. code-block:: console

   $ uv run my_program.py

The file ``uv.lock`` in the folder has the exact versions of all packages. If you copy the
folder to another computer, ``uv run`` installs the same ones there.

To update to the newest version:

.. code-block:: console

   $ uv add --upgrade-package hardware-control hardware-control

With pip
--------

In a virtual environment:

.. code-block:: console

   $ pip install hardware-control
   $ pip install -U hardware-control    # update

Optional parts
--------------

Some parts need more packages. Add their names in brackets, for example
``uv add "hardware-control[hdf5,camera]"``:

.. list-table::
   :widths: 20 80

   * - ``camera``
     - Webcams and network cameras
   * - ``hdf5``
     - Save data as HDF5
   * - ``parquet``
     - Save data as Parquet
   * - ``mcp``
     - Let an AI assistant use your program, see :doc:`remote_access`
   * - ``server``
     - The server of the :doc:`web monitor <web_monitor>`

Only the command line programs
------------------------------

On a computer that only needs programs such as ``hc-query``:

.. code-block:: console

   $ uv tool install hardware-control

Work on Hardware Control itself
-------------------------------

To add an instrument or fix a problem, get the source code:

.. code-block:: console

   $ git clone https://github.com/FSIBT/hardware-control.git
   $ cd hardware-control
   $ uv sync --extra test
   $ uv run python examples/small_lab.py
   $ uv run pytest

Your changes to the code are used at the next start, without installing it again. See
:doc:`how_to_contribute`.
