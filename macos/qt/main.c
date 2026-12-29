// Keep Qt, capture, microphone and Quartz in the same macOS permission identity.
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char path[PATH_MAX], resources[PATH_MAX], deps[PATH_MAX];
    uint32_t size = sizeof(path);
    if (_NSGetExecutablePath(path, &size) != 0) return 1;
    char *slash = strrchr(path, '/');
    if (!slash) return 1;
    *slash = '\0';
    if (chdir(path) || chdir("../Resources") || !getcwd(resources, sizeof(resources))) return 1;
    if (snprintf(deps, sizeof(deps), "%s/qt-deps:%s", resources, PY_SITE) >= sizeof(deps)) return 1;
    setenv("PYTHONHOME", PY_PREFIX, 1);
    setenv("PYTHONPATH", deps, 1);
    char qt_plugins[PATH_MAX];
    if (snprintf(qt_plugins, sizeof(qt_plugins), "%s/PyQt5/Qt5/plugins", PY_SITE) < (int)sizeof(qt_plugins)
        && access(qt_plugins, R_OK | X_OK) == 0) {
        setenv("QT_PLUGIN_PATH", qt_plugins, 1);
    } else {
        setenv("QT_PLUGIN_PATH", PY_PREFIX "/plugins", 1);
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
