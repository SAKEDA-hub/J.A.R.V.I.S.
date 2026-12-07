#include "theme.h"

#include <QColor>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonDocument>
#include <QJsonObject>
#include <QRegularExpression>
#include <QStandardPaths>
#include <cmath>

Theme::Theme(QObject *parent)
    : QObject(parent),
      m_directory(QDir::homePath() + "/.local/state/omarchy/current") {
    m_debounce.setSingleShot(true);
    m_debounce.setInterval(80);
    connect(&m_watcher, &QFileSystemWatcher::directoryChanged, this, [this] { m_debounce.start(); });
    connect(&m_watcher, &QFileSystemWatcher::fileChanged, this, [this] { m_debounce.start(); });
    connect(&m_debounce, &QTimer::timeout, this, &Theme::reloadOmarchy);

    if (!qEnvironmentVariableIsEmpty("HYPRLAND_INSTANCE_SIGNATURE"))
        m_hyprctl = QStandardPaths::findExecutable("hyprctl");

    connect(&m_roundingProc, &QProcess::finished, this, [this](int code, QProcess::ExitStatus status) {
        const auto val = QJsonDocument::fromJson(m_roundingProc.readAllStandardOutput()).object().value("int");
        if (code == 0 && status == QProcess::NormalExit && val.isDouble() && val.toInt(-1) >= 0) {
            if (val.toInt() != m_hyprRadius) {
                m_hyprRadius = val.toInt();
                emit changed();
            }
        }
    });

    reloadOmarchy();
    refreshRounding();
}

Theme::~Theme() {
    if (m_roundingProc.state() != QProcess::NotRunning) {
        m_roundingProc.kill();
        m_roundingProc.waitForFinished(500);
    }
}

void Theme::setPreset(const QString &preset) {
    if (preset.isEmpty() || preset == m_preset)
        return;
    m_preset = preset;
    emit changed();
}

void Theme::refreshRounding() {
    if (m_hyprctl.isEmpty() || m_roundingProc.state() != QProcess::NotRunning)
        return;
    m_roundingProc.start(m_hyprctl, {"-j", "getoption", "decoration:rounding"});
}

QString Theme::readAccent(const QString &path) {
    QFile file(path);
    if (file.open(QIODevice::ReadOnly)) {
        const QRegularExpression re(R"re(^\s*accent\s*=\s*["'](#[0-9a-fA-F]{6})["'])re",
                                    QRegularExpression::MultilineOption);
        const auto match = re.match(QString::fromUtf8(file.readAll()));
        if (match.hasMatch())
            return match.captured(1);
    }
    return "#00D8FF";
}

void Theme::reloadOmarchy() {
    const QString colorsPath = m_directory + "/theme/colors.toml";
    const QString nextAccent = readAccent(colorsPath);
    if (nextAccent != m_omarchyAccent) {
        m_omarchyAccent = nextAccent;
        emit changed();
    }
    const QStringList watchList = {m_directory, m_directory + "/theme", colorsPath};
    for (const QString &p : watchList) {
        if (QFileInfo::exists(p) && !m_watcher.files().contains(p) && !m_watcher.directories().contains(p))
            m_watcher.addPath(p);
    }
}

QString Theme::accent() const {
    if (m_preset == "stark_gold") return "#FFB703";
    if (m_preset == "emerald_hud") return "#10F29A";
    if (m_preset == "omarchy_live") return m_omarchyAccent;
    return "#00D8FF";
}

QString Theme::accentDim() const {
    QColor c(accent());
    c.setAlphaF(0.16);
    return c.name(QColor::HexArgb);
}

QString Theme::secondary() const {
    if (m_preset == "stark_gold") return "#FB5607";
    if (m_preset == "emerald_hud") return "#38BDF8";
    if (m_preset == "omarchy_live") return "#94A3B8";
    return "#FFB84D";
}

QString Theme::bgWindow() const {
    if (m_preset == "stark_gold") return "#0C0908";
    if (m_preset == "emerald_hud") return "#060D0A";
    if (m_preset == "omarchy_live") return "#0B0D12";
    return "#070B12";
}

QString Theme::bgSidebar() const {
    if (m_preset == "stark_gold") return "#120E0C";
    if (m_preset == "emerald_hud") return "#0A1511";
    if (m_preset == "omarchy_live") return "#10131A";
    return "#0B111C";
}

QString Theme::bgCard() const {
    if (m_preset == "stark_gold") return "#191310";
    if (m_preset == "emerald_hud") return "#0F1E18";
    if (m_preset == "omarchy_live") return "#161A23";
    return "#101826";
}

QString Theme::bgCardAlt() const {
    if (m_preset == "stark_gold") return "#221915";
    if (m_preset == "emerald_hud") return "#142921";
    if (m_preset == "omarchy_live") return "#1D222E";
    return "#162133";
}

QString Theme::border() const {
    QColor c(accent());
    c.setAlphaF(0.24);
    return c.name(QColor::HexArgb);
}

QString Theme::accentForeground() const {
    QColor c(accent());
    auto lin = [](double v) { return v <= 0.03928 ? v / 12.92 : std::pow((v + 0.055) / 1.055, 2.4); };
    const double lum = 0.2126 * lin(c.redF()) + 0.7152 * lin(c.greenF()) + 0.0722 * lin(c.blueF());
    return lum > 0.35 ? "#060A10" : "#FFFFFF";
}
