#pragma once

#include <QFileSystemWatcher>
#include <QObject>
#include <QProcess>
#include <QTimer>

class Theme : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString preset READ preset WRITE setPreset NOTIFY changed)
    Q_PROPERTY(QString accent READ accent NOTIFY changed)
    Q_PROPERTY(QString accentDim READ accentDim NOTIFY changed)
    Q_PROPERTY(QString accentForeground READ accentForeground NOTIFY changed)
    Q_PROPERTY(QString secondary READ secondary NOTIFY changed)
    Q_PROPERTY(QString bgWindow READ bgWindow NOTIFY changed)
    Q_PROPERTY(QString bgSidebar READ bgSidebar NOTIFY changed)
    Q_PROPERTY(QString bgCard READ bgCard NOTIFY changed)
    Q_PROPERTY(QString bgCardAlt READ bgCardAlt NOTIFY changed)
    Q_PROPERTY(QString border READ border NOTIFY changed)
    Q_PROPERTY(QString textPrimary READ textPrimary NOTIFY changed)
    Q_PROPERTY(QString textSecondary READ textSecondary NOTIFY changed)
    Q_PROPERTY(QString danger READ danger NOTIFY changed)
    Q_PROPERTY(QString success READ success NOTIFY changed)
    Q_PROPERTY(QString warning READ warning NOTIFY changed)
    Q_PROPERTY(int radius READ radius NOTIFY changed)
    Q_PROPERTY(QString omarchyAccent READ omarchyAccent NOTIFY changed)

public:
    explicit Theme(QObject *parent = nullptr);
    ~Theme() override;

    QString preset() const { return m_preset; }
    void setPreset(const QString &preset);

    QString accent() const;
    QString accentDim() const;
    QString accentForeground() const;
    QString secondary() const;
    QString bgWindow() const;
    QString bgSidebar() const;
    QString bgCard() const;
    QString bgCardAlt() const;
    QString border() const;
    QString textPrimary() const { return "#EBF4FF"; }
    QString textSecondary() const { return "#8EA4BF"; }
    QString danger() const { return "#FF4D6D"; }
    QString success() const { return "#2CE59B"; }
    QString warning() const { return "#FFB84D"; }
    int radius() const { return m_preset == "omarchy_live" ? m_hyprRadius : 12; }
    QString omarchyAccent() const { return m_omarchyAccent; }

signals:
    void changed();

private:
    void reloadOmarchy();
    void refreshRounding();
    static QString readAccent(const QString &path);

    QString m_preset = "stark_cyan";
    QString m_directory;
    QString m_omarchyAccent = "#00D8FF";
    int m_hyprRadius = 8;
    QFileSystemWatcher m_watcher;
    QTimer m_debounce;
    QString m_hyprctl;
    QProcess m_roundingProc;
};
