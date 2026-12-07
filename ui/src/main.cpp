// J.A.R.V.I.S. Native Studio — Qt6 Quick (QML) desktop control center for Omarchy Linux.

#include <QDir>
#include <QFileInfo>
#include <QGuiApplication>
#include <QIcon>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickStyle>
#include <QUrl>

#include "backend.h"
#include "theme.h"

static QString resolveProjectRoot() {
    const QString envRoot = qEnvironmentVariable("JARVIS_ROOT");
    if (!envRoot.isEmpty() && QFileInfo::exists(envRoot + "/config/config.yaml"))
        return QDir(envRoot).absolutePath();

    // Binary lives at <root>/ui/build/jarvis-ui
    QDir dir(QCoreApplication::applicationDirPath());
    for (int i = 0; i < 4; ++i) {
        if (QFileInfo::exists(dir.absolutePath() + "/config/config.yaml"))
            return dir.absolutePath();
        if (!dir.cdUp())
            break;
    }
    return QDir::homePath() + "/jarvis-assistant";
}

int main(int argc, char *argv[]) {
    QGuiApplication app(argc, argv);
    app.setApplicationName("jarvis-studio");
    app.setApplicationDisplayName("J.A.R.V.I.S. Studio");
    app.setApplicationVersion("0.1.0");
    app.setDesktopFileName("jarvis-studio");
    app.setWindowIcon(QIcon(":/jarvis-studio.svg"));

    QQuickStyle::setStyle("Material");

    const QString root = resolveProjectRoot();
    Theme theme;
    JarvisBridge bridge(root);

    QObject::connect(&bridge, &JarvisBridge::themePresetSynced, &theme, &Theme::setPreset);

    QQmlApplicationEngine engine;
    const bool cliFullscreen = app.arguments().contains("--fullscreen");
    engine.rootContext()->setContextProperty("theme", &theme);
    engine.rootContext()->setContextProperty("jarvis", &bridge);
    engine.rootContext()->setContextProperty("cliFullscreen", cliFullscreen);
    engine.load(QUrl("qrc:/Main.qml"));
    if (engine.rootObjects().isEmpty())
        return 1;

    return app.exec();
}
