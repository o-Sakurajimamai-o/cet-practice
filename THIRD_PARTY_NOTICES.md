# Third-party notices

The offline dictionary contains definitions and phonetics derived from [ECDICT](https://github.com/skywind3000/ECDICT). See [the MIT license](third_party_licenses/ECDICT/LICENSE).

The Windows desktop app includes Electron. The runtime and Chromium notices are distributed inside the desktop directory in LICENSE and LICENSES.chromium.html.

This release bundles a Python runtime, selected Python server libraries, and a compiled React interface. The following list includes runtime and build-tool distributions from the clean build environment. Development tools are not all bundled into the executable. Their original license texts are preserved in third_party_licenses/.

| Distribution | Version | License |
|---|---|---|
| altgraph | 0.17.5 | MIT |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.15.1 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| fastapi | 0.162.0 | MIT |
| h11 | 0.16.0 | MIT |
| idna | 3.20 | BSD-3-Clause |
| opentelemetry-api | 1.45.1 | Apache-2.0 |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pefile | 2024.8.26 | MIT |
| pip | 25.0.1 | MIT |
| pydantic | 2.14.1 | MIT |
| pydantic_core | 2.50.1 | MIT |
| pyinstaller | 6.22.3 | GPLv2-or-later with a special exception which allows to use PyInstaller to build and distribute non-free programs (inclu |
| pyinstaller-hooks-contrib | 2026.9 | See license files |
| python-multipart | 0.0.32 | Apache-2.0 |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause |
| setuptools | 84.2.1 | MIT |
| starlette | 1.9.0 | BSD-3-Clause |
| typing-inspection | 0.4.4 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| uvicorn | 0.54.0 | BSD-3-Clause |

Frontend runtime packages: React/React DOM 18.3.1, React Router 6.x and Scheduler, under their bundled MIT notices. See the checked-in package-lock.json for exact resolved versions. PDF importer dependencies are separate and are not shipped in the executable.

macOS packages additionally bundle pyobjc-core 12.2.2 and pyobjc-framework-Cocoa 12.2.2 (MIT), for the native menu bar. Their license files and the resolved macOS build environment are included inside the application bundle. The application uses system AppKit/Foundation frameworks provided by macOS.
