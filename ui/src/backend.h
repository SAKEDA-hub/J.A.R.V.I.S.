#pragma once

#include <QJsonObject>
#include <QLocalSocket>
#include <QObject>
#include <QTimer>
#include <QVariantList>
#include <QVariantMap>

class JarvisBridge : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool connected READ connected NOTIFY connectionChanged)
    Q_PROPERTY(QString daemonState READ daemonState NOTIFY runtimeChanged)
    Q_PROPERTY(QString statusMessage READ statusMessage NOTIFY runtimeChanged)
    Q_PROPERTY(bool micMuted READ micMuted NOTIFY runtimeChanged)
    Q_PROPERTY(bool wakeWordActive READ wakeWordActive NOTIFY runtimeChanged)
    Q_PROPERTY(double audioLevel READ audioLevel NOTIFY audioLevelChanged)
    Q_PROPERTY(bool hasPendingConfirmation READ hasPendingConfirmation NOTIFY confirmationChanged)
    Q_PROPERTY(QVariantMap pendingConfirmation READ pendingConfirmation NOTIFY confirmationChanged)
    Q_PROPERTY(QVariantMap telemetry READ telemetry NOTIFY telemetryChanged)
    Q_PROPERTY(QVariantList transcript READ transcript NOTIFY transcriptChanged)
    Q_PROPERTY(QVariantList logs READ logs NOTIFY logsChanged)
    Q_PROPERTY(QVariantList tasks READ tasks NOTIFY tasksChanged)
    Q_PROPERTY(QVariantList auditLog READ auditLog NOTIFY auditChanged)
    Q_PROPERTY(QVariantMap config READ config NOTIFY settingsChanged)
    Q_PROPERTY(QVariantMap permissions READ permissions NOTIFY settingsChanged)
    Q_PROPERTY(QVariantList customCommands READ customCommands NOTIFY settingsChanged)
    Q_PROPERTY(QVariantMap secrets READ secrets NOTIFY settingsChanged)
    Q_PROPERTY(QVariantList audioDevices READ audioDevices NOTIFY settingsChanged)
    Q_PROPERTY(QVariantMap capabilities READ capabilities NOTIFY settingsChanged)
    Q_PROPERTY(QString toastMessage READ toastMessage NOTIFY toastChanged)

public:
    explicit JarvisBridge(const QString &projectRoot, QObject *parent = nullptr);

    bool connected() const { return m_connected; }
    QString daemonState() const { return m_daemonState; }
    QString statusMessage() const { return m_statusMessage; }
    bool micMuted() const { return m_micMuted; }
    bool wakeWordActive() const { return m_wakeWordActive; }
    double audioLevel() const { return m_audioLevel; }
    bool hasPendingConfirmation() const { return !m_pendingConfirmation.isEmpty(); }
    QVariantMap pendingConfirmation() const { return m_pendingConfirmation; }
    QVariantMap telemetry() const { return m_telemetry; }
    QVariantList transcript() const { return m_transcript; }
    QVariantList logs() const { return m_logs; }
    QVariantList tasks() const { return m_tasks; }
    QVariantList auditLog() const { return m_auditLog; }
    QVariantMap config() const { return m_config; }
    QVariantMap permissions() const { return m_permissions; }
    QVariantList customCommands() const { return m_customCommands; }
    QVariantMap secrets() const { return m_secrets; }
    QVariantList audioDevices() const { return m_audioDevices; }
    QVariantMap capabilities() const { return m_capabilities; }
    QString toastMessage() const { return m_toastMessage; }

    Q_INVOKABLE void togglePtt();
    Q_INVOKABLE void sendText(const QString &text, bool speak = true);
    Q_INVOKABLE void confirmPending();
    Q_INVOKABLE void cancelPending();
    Q_INVOKABLE void toggleMute();
    Q_INVOKABLE void toggleWakeWord();
    Q_INVOKABLE void stopSpeaking();
    Q_INVOKABLE void abortTask(bool cancelBackground = false);
    Q_INVOKABLE void clearContext();
    Q_INVOKABLE void testVoice(const QString &sampleText = QString());
    Q_INVOKABLE void saveConfigPatch(const QVariantMap &patch);
    Q_INVOKABLE void savePermissions(const QVariantMap &perms);
    Q_INVOKABLE void saveCustomCommands(const QVariantList &commands);
    Q_INVOKABLE void saveSecrets(const QVariantMap &updates);
    Q_INVOKABLE void cancelTask(const QString &taskId);
    Q_INVOKABLE void startDaemon();
    Q_INVOKABLE void stopDaemon();
    Q_INVOKABLE void copyToClipboard(const QString &text);
    Q_INVOKABLE QString projectRoot() const { return m_projectRoot; }

signals:
    void connectionChanged();
    void runtimeChanged();
    void audioLevelChanged();
    void confirmationChanged();
    void telemetryChanged();
    void transcriptChanged();
    void logsChanged();
    void tasksChanged();
    void auditChanged();
    void settingsChanged();
    void toastChanged();
    void themePresetSynced(const QString &preset);

private:
    void tryConnect();
    void onReadyRead();
    void handleMessage(const QJsonObject &obj);
    void applySettings(const QJsonObject &settings);
    void sendJson(const QJsonObject &obj);
    void showToast(const QString &msg);

    QString m_projectRoot;
    QString m_socketPath;
    QLocalSocket m_socket;
    QTimer m_reconnectTimer;
    QTimer m_toastTimer;
    QByteArray m_buffer;

    bool m_connected = false;
    QString m_daemonState = "idle";
    QString m_statusMessage = "Подключение к Jarvis Core...";
    bool m_micMuted = false;
    bool m_wakeWordActive = true;
    double m_audioLevel = 0.0;

    QVariantMap m_pendingConfirmation;
    QVariantMap m_telemetry;
    QVariantList m_transcript;
    QVariantList m_logs;
    QVariantList m_tasks;
    QVariantList m_auditLog;
    QVariantMap m_config;
    QVariantMap m_permissions;
    QVariantList m_customCommands;
    QVariantMap m_secrets;
    QVariantList m_audioDevices;
    QVariantMap m_capabilities;
    QString m_toastMessage;
};
