# Third-party software

The Windows installer creates a separate project-local Python environment and installs the pinned distributions from their package repositories. ExifTool has a separate optional installer. The workbench source distribution contains its own code, tests, installation scripts and documentation. The local runtime, wheels, Qt libraries, Perl distribution and research data are excluded from source control.

The following inventory was checked against the installed Windows wheel metadata and accompanying notices. Local links open the license files after installation. Versions are also recorded in the [dependency lock](../requirements.lock). Python 3.12.16 supplied the tested interpreter. [Python license and included software notices](https://docs.python.org/3.12/license.html)

| Installed component | Version | Terms listed by the installed distribution |
|---|---|---|
| NumPy | 2.5.5 | Package expression BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0. The wheel also identifies OpenBLAS, LAPACK and GCC runtime terms. [Wheel license and bundled-library notices](../.venv/Lib/site-packages/numpy-2.5.5.dist-info/licenses/LICENSE.txt) |
| Pillow | 13.0.0 | MIT-CMU. [License](../.venv/Lib/site-packages/pillow-13.0.0.dist-info/licenses/LICENSE) · [Bundled component inventory](../.venv/Lib/site-packages/pillow-13.0.0.dist-info/sboms/pillow-13.0.0.cdx.json) |
| tifffile | 2026.11.26 | BSD-3-Clause. [License](../.venv/Lib/site-packages/tifffile-2026.11.26.dist-info/licenses/LICENSE) |
| Matplotlib | 3.11.2 | Matplotlib license agreement, PSF-style. [License](../.venv/Lib/site-packages/matplotlib-3.11.2.dist-info/LICENSE) · [DejaVu fonts](../.venv/Lib/site-packages/matplotlib/mpl-data/fonts/ttf/LICENSE_DEJAVU) · [STIX fonts](../.venv/Lib/site-packages/matplotlib/mpl-data/fonts/ttf/LICENSE_STIX) |
| contourpy | 1.4.0 | BSD-3-Clause. [License](../.venv/Lib/site-packages/contourpy-1.4.0.dist-info/licenses/LICENSE) |
| cycler | 0.12.1 | BSD-3-Clause. [License](../.venv/Lib/site-packages/cycler-0.12.1.dist-info/LICENSE) |
| fonttools | 4.69.1 | MIT, with separate third-party notices. [License](../.venv/Lib/site-packages/fonttools-4.69.1.dist-info/licenses/LICENSE) · [External notices](../.venv/Lib/site-packages/fonttools-4.69.1.dist-info/licenses/LICENSE.external) |
| kiwisolver | 1.5.1 | Modified BSD, three clauses. [License](../.venv/Lib/site-packages/kiwisolver-1.5.1.dist-info/licenses/LICENSE) |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause. [Apache](../.venv/Lib/site-packages/packaging-26.4.dist-info/licenses/LICENSE.APACHE) · [BSD](../.venv/Lib/site-packages/packaging-26.4.dist-info/licenses/LICENSE.BSD) |
| pyparsing | 3.3.3 | MIT. [License](../.venv/Lib/site-packages/pyparsing-3.3.3.dist-info/licenses/LICENSE) |
| python-dateutil | 4.0.0 | BSD-3-Clause in this release. [License](../.venv/Lib/site-packages/python_dateutil-4.0.0.dist-info/licenses/LICENSE) |
| tzdata | 2026.6 | Apache-2.0 for the package. [License and data notices](../.venv/Lib/site-packages/tzdata-2026.6.dist-info/licenses/LICENSE) |
| PySide6, PySide6_Essentials, PySide6_Addons and shiboken6 | 6.12.1 | Wheel expression LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only. [Qt for Python licenses](https://doc.qt.io/qtforpython-6/licenses.html) · [LGPL v3](https://www.gnu.org/licenses/lgpl-3.0.html) · [GPL v2](https://www.gnu.org/licenses/old-licenses/gpl-2.0.html) · [GPL v3](https://www.gnu.org/licenses/gpl-3.0.html) |
| PySide6_Pdf and PySide6_WebEngine | 6.12.1.140 | Installed PySide6 dependencies with the same distribution-level expression. Qt publishes additional module and third-party notices. [Qt PDF](https://doc.qt.io/qt-6/qtpdf-index.html#licenses-and-attributions) · [Qt WebEngine](https://doc.qt.io/qt-6/qtwebengine-index.html#licenses-and-attributions) |
| pytest | 9.2.0 | MIT. [License](../.venv/Lib/site-packages/pytest-9.2.0.dist-info/licenses/LICENSE) |
| iniconfig | 2.3.1 | MIT. [License](../.venv/Lib/site-packages/iniconfig-2.3.1.dist-info/licenses/LICENSE) |
| pluggy | 1.7.0 | MIT. [License](../.venv/Lib/site-packages/pluggy-1.7.0.dist-info/licenses/LICENSE) |
| colorama | 0.4.6 | BSD-3-Clause. [License](../.venv/Lib/site-packages/colorama-0.4.6.dist-info/licenses/LICENSE.txt) |
| Pygments | 2.21.0 | BSD-2-Clause. [License](../.venv/Lib/site-packages/pygments-2.21.0.dist-info/licenses/LICENSE) |
| pip, installation tool | 26.2.2 in tested environment | MIT with separate notices for vendored components. [License](../.venv/Lib/site-packages/pip-26.2.2.dist-info/licenses/LICENSE.txt) · [Vendored component notices](../.venv/Lib/site-packages/pip-26.2.2.dist-info/licenses/src/pip/_vendor/) |

Qt's binding metadata and the framework's individual module licenses describe different components. The running GUI uses Qt Core, Gui and Widgets through the installed PySide6 shared libraries. Qt lists additional component-specific licenses and third-party attributions in its documentation. [Qt third-party licenses](https://doc.qt.io/qt-6/licenses-used-in-qt.html) · [Qt open-source licensing](https://www.qt.io/development/open-source-lgpl-obligations)

ExifTool 13.68 uses the same terms as Perl, with the Perl Artistic License or GPL options. The separately installed Windows package includes Strawberry Perl and a CC0 launcher by Oliver Betz. The optional installer retains its original notices. [ExifTool release license statement](https://github.com/exiftool/exiftool/blob/13.68/README) · [Perl licensing](https://dev.perl.org/licenses/) · [Windows packaging notice](../.tools/exiftool-13.68_64/exiftool_files/readme_windows.txt) · [Strawberry Perl license archive](../.tools/exiftool-13.68_64/exiftool_files/Licenses_Strawberry_Perl.zip) · [Launcher CC0 terms](https://creativecommons.org/publicdomain/zero/1.0/legalcode)

FlirImageExtractor was reviewed as a candidate. The public AX8 example remained a development test input outside the distributed project. See the [reader evaluation and sample provenance](../soilrob/reader_notes.md).
