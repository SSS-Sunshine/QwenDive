// Keep Qt, capture, microphone and Quartz in the same macOS permission identity.
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char path[PATH_MAX], resources[PATH_MAX], deps[PATH_MAX], py_home[PATH_MAX], py_site[PATH_MAX];
    uint32_t size = sizeof(path);
    if (_NSGetExecutablePath(path, &size) != 0) return 1;
    char *slash = strrchr(path, '/');
    if (!slash) return 1;
    *slash = '\0';
    if (chdir(path) || chdir("../Resources") || !getcwd(resources, sizeof(resources))) return 1;

#ifdef QWENDIVE_BUNDLED_PYTHON
    if (snprintf(py_home, sizeof(py_home), "%s/runtime/python", resources) >= (int)sizeof(py_home)) return 1;
    if (snprintf(py_site, sizeof(py_site), "%s/runtime/python/lib/python" PY_VER "/site-packages", resources) >= (int)sizeof(py_site)) return 1;
#else
    if (snprintf(py_home, sizeof(py_home), "%s", PY_PREFIX) >= (int)sizeof(py_home)) return 1;
    if (snprintf(py_site, sizeof(py_site), "%s", PY_SITE) >= (int)sizeof(py_site)) return 1;
#endif

    if (snprintf(deps, sizeof(deps), "%s/qt-deps:%s", resources, py_site) >= (int)sizeof(deps)) return 1;
    setenv("PYTHONHOME", py_home, 1);
    setenv("PYTHONPATH", deps, 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONUTF8", "1", 1);

    char qt_plugins[PATH_MAX];
    if (snprintf(qt_plugins, sizeof(qt_plugins), "%s/PyQt5/Qt5/plugins", py_site) < (int)sizeof(qt_plugins)
        && access(qt_plugins, R_OK | X_OK) == 0) {
        setenv("QT_PLUGIN_PATH", qt_plugins, 1);
    } else if (snprintf(qt_plugins, sizeof(qt_plugins), "%s/plugins", py_home) < (int)sizeof(qt_plugins)
        && access(qt_plugins, R_OK | X_OK) == 0) {
        setenv("QT_PLUGIN_PATH", qt_plugins, 1);
    }

    char **args = calloc(argc + 5, sizeof(char *));
    if (!args) return 1;
    args[0] = argv[0];
    args[1] = "-Bsu";
    args[2] = "-m";
    args[3] = "macos.qt.launch";
    for (int i = 1; i < argc; i++) args[i + 3] = argv[i];
    int result = Py_BytesMain(argc + 3, args);
    free(args);
    return result;
}
