#include "backend.h"

#include <QClipboard>
#include <QDir>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QProcess>

namespace {
QString socketPathForRoot(const QString &projectRoot) {
    const QString configured = qEnvironmentVariable("JARVIS_IPC_SOCKET");
    if (!configured.isEmpty())
        return configured;
    const QString runtimeDir = qEnvironmentVariable("XDG_RUNTIME_DIR");
    if (!runtimeDir.isEmpty())
        return QDir(runtimeDir).filePath("jarvis.ipc");
    return QDir(projectRoot).filePath("runtime/jarvis.ipc");
}
}

JarvisBridge::JarvisBridge(const QString &projectRoot, QObject *parent)
    : QObject(parent),
      m_projectRoot(projectRoot),
      m_socketPath(socketPathForRoot(projectRoot)) {
    connect(&m_socket, &QLocalSocket::connected, this, [this] {
        m_connected = true;
        m_statusMessage = "Подключено к Jarvis Core.";
        emit connectionChanged();
        emit runtimeChanged();
    });
    connect(&m_socket, &QLocalSocket::disconnected, this, [this] {
        m_connected = false;
        m_statusMessage = "Jarvis Core не запущен — нажмите «Запустить ядро».";
        m_audioLevel = 0.0;
        emit connectionChanged();
        emit runtimeChanged();
        emit audioLevelChanged();
    });
    connect(&m_socket, &QLocalSocket::readyRead, this, &JarvisBridge::onReadyRead);

    m_reconnectTimer.setInterval(1200);
    connect(&m_reconnectTimer, &QTimer::timeout, this, &JarvisBridge::tryConnect);
    m_reconnectTimer.start();

    m_toastTimer.setSingleShot(true);
    m_toastTimer.setInterval(3200);
    connect(&m_toastTimer, &QTimer::timeout, this, [this] {
        m_toastMessage.clear();
        emit toastChanged();
    });

    tryConnect();
}

void JarvisBridge::tryConnect() {
    if (m_socket.state() == QLocalSocket::ConnectedState ||
        m_socket.state() == QLocalSocket::ConnectingState)
        return;
    m_socket.connectToServer(m_socketPath);
}

void JarvisBridge::sendJson(const QJsonObject &obj) {
    if (m_socket.state() != QLocalSocket::ConnectedState) {
        showToast("Jarvis Core не запущен.");
        return;
    }
    QByteArray line = QJsonDocument(obj).toJson(QJsonDocument::Compact);
    line.append('\n');
    m_socket.write(line);
    m_socket.flush();
}

void JarvisBridge::onReadyRead() {
    m_buffer.append(m_socket.readAll());
    while (true) {
        const int nl = m_buffer.indexOf('\n');
        if (nl < 0)
            break;
        const QByteArray raw = m_buffer.left(nl).trimmed();
        m_buffer.remove(0, nl + 1);
        if (raw.isEmpty())
            continue;
        QJsonParseError err{};
        const QJsonDocument doc = QJsonDocument::fromJson(raw, &err);
        if (err.error == QJsonParseError::NoError && doc.isObject())
            handleMessage(doc.object());
    }
}

void JarvisBridge::applySettings(const QJsonObject &settings) {
    m_config = settings.value("config").toObject().toVariantMap();
    m_permissions = settings.value("permissions").toObject().toVariantMap();
    m_customCommands = settings.value("commands").toObject().value("commands").toArray().toVariantList();
    m_secrets = settings.value("secrets").toObject().toVariantMap();

    const QString preset = m_config.value("ui").toMap().value("theme_preset").toString();
    if (!preset.isEmpty())
        emit themePresetSynced(preset);

    emit settingsChanged();
}

void JarvisBridge::handleMessage(const QJsonObject &obj) {
    const QString type = obj.value("type").toString();

    if (type == "snapshot") {
        const QJsonObject rt = obj.value("runtime").toObject();
        m_daemonState = rt.value("state").toString("idle");
        m_statusMessage = rt.value("message").toString();
        m_micMuted = rt.value("mic_muted").toBool(false);
        m_wakeWordActive = rt.value("wake_word_active").toBool(true);
        m_audioLevel = rt.value("audio_level").toDouble(0.0);
        m_telemetry = rt.value("telemetry").toObject().toVariantMap();
        m_transcript = rt.value("transcript").toArray().toVariantList();
        m_logs = rt.value("logs").toArray().toVariantList();
        m_tasks = rt.value("tasks").toArray().toVariantList();
        m_pendingConfirmation = rt.value("pending_confirmation").toObject().toVariantMap();
        m_auditLog = obj.value("audit").toArray().toVariantList();
        m_audioDevices = obj.value("audio_devices").toArray().toVariantList();
        m_capabilities = obj.value("capabilities").toObject().toVariantMap();

        applySettings(obj.value("settings").toObject());

        emit runtimeChanged();
        emit audioLevelChanged();
        emit telemetryChanged();
        emit transcriptChanged();
        emit logsChanged();
        emit tasksChanged();
        emit confirmationChanged();
        emit auditChanged();
        return;
    }

    if (type == "state") {
        m_daemonState = obj.value("state").toString(m_daemonState);
        m_statusMessage = obj.value("message").toString(m_statusMessage);
        if (obj.contains("mic_muted"))
            m_micMuted = obj.value("mic_muted").toBool();
        if (obj.contains("wake_word_active"))
            m_wakeWordActive = obj.value("wake_word_active").toBool();
        emit runtimeChanged();
        return;
    }

    if (type == "audio_level") {
        m_audioLevel = obj.value("level").toDouble(0.0);
        emit audioLevelChanged();
        return;
    }

    if (type == "telemetry") {
        m_telemetry = obj.value("telemetry").toObject().toVariantMap();
        emit telemetryChanged();
        return;
    }

    if (type == "transcript_item") {
        m_transcript.append(obj.value("item").toObject().toVariantMap());
        if (m_transcript.size() > 150)
            m_transcript.removeFirst();
        emit transcriptChanged();
        return;
    }

    if (type == "log") {
        m_logs.append(obj.value("entry").toObject().toVariantMap());
        if (m_logs.size() > 250)
            m_logs.removeFirst();
        emit logsChanged();
        return;
    }

    if (type == "confirmation") {
        if (obj.value("pending").isObject())
            m_pendingConfirmation = obj.value("pending").toObject().toVariantMap();
        else
            m_pendingConfirmation.clear();
        emit confirmationChanged();
        return;
    }

    if (type == "task_update") {
        const QVariantMap updated = obj.value("task").toObject().toVariantMap();
        const QString id = updated.value("id").toString();
        bool replaced = false;
        for (int i = 0; i < m_tasks.size(); ++i) {
            if (m_tasks[i].toMap().value("id").toString() == id) {
                m_tasks[i] = updated;
                replaced = true;
                break;
            }
        }
        if (!replaced)
            m_tasks.prepend(updated);
        emit tasksChanged();
        return;
    }

    if (type == "settings_update") {
        applySettings(obj.value("settings").toObject());
        return;
    }

    if (type == "audit_update") {
        m_auditLog = obj.value("audit").toArray().toVariantList();
        emit auditChanged();
        return;
    }
}

void JarvisBridge::showToast(const QString &msg) {
    m_toastMessage = msg;
    emit toastChanged();
    m_toastTimer.start();
}

void JarvisBridge::togglePtt() { sendJson({{"cmd", "ptt"}}); }

void JarvisBridge::sendText(const QString &text, bool speak) {
    const QString trimmed = text.trimmed();
    if (trimmed.isEmpty())
        return;
    sendJson({{"cmd", "ask"}, {"text", trimmed}, {"speak", speak}});
}

void JarvisBridge::confirmPending() { sendJson({{"cmd", "confirm_pending"}, {"speak", true}}); }
void JarvisBridge::cancelPending() { sendJson({{"cmd", "cancel_pending"}, {"speak", true}}); }
void JarvisBridge::toggleMute() { sendJson({{"cmd", "toggle_mute"}}); }
void JarvisBridge::toggleWakeWord() { sendJson({{"cmd", "toggle_wake_word"}}); }
void JarvisBridge::stopSpeaking() { sendJson({{"cmd", "stop_speaking"}}); }

void JarvisBridge::abortTask(bool cancelBackground) {
    sendJson({{"cmd", "abort_task"}, {"cancel_background", cancelBackground}});
    showToast("Задача прервана.");
}

void JarvisBridge::clearContext() {
    sendJson({{"cmd", "clear_context"}});
    showToast("Контекст диалога очищен.");
}

void JarvisBridge::testVoice(const QString &sampleText) {
    QJsonObject payload{{"cmd", "test_voice"}};
    if (!sampleText.trimmed().isEmpty())
        payload["text"] = sampleText.trimmed();
    sendJson(payload);
    showToast("Воспроизвожу тест голоса...");
}

void JarvisBridge::saveConfigPatch(const QVariantMap &patch) {
    sendJson({{"cmd", "update_config"}, {"patch", QJsonObject::fromVariantMap(patch)}});
    showToast("Настройки сохранены и применены.");
}

void JarvisBridge::savePermissions(const QVariantMap &perms) {
    sendJson({{"cmd", "update_permissions"}, {"permissions", QJsonObject::fromVariantMap(perms)}});
    showToast("Политика безопасности обновлена.");
}

void JarvisBridge::saveCustomCommands(const QVariantList &commands) {
    QJsonObject doc;
    doc["commands"] = QJsonArray::fromVariantList(commands);
    sendJson({{"cmd", "update_commands"}, {"commands", doc}});
    showToast("Пользовательские команды сохранены.");
}

void JarvisBridge::saveSecrets(const QVariantMap &updates) {
    sendJson({{"cmd", "update_secrets"}, {"secrets", QJsonObject::fromVariantMap(updates)}});
    showToast("Ключи .env безопасно сохранены (chmod 600).");
}

void JarvisBridge::cancelTask(const QString &taskId) {
    sendJson({{"cmd", "cancel_task"}, {"task_id", taskId}});
    showToast("Отменяю задачу...");
}

void JarvisBridge::startDaemon() {
    const QString pythonBin = m_projectRoot + "/.venv/bin/python";
    if (!QFile::exists(pythonBin)) {
        showToast("Не найдено окружение .venv — запустите scripts/install.sh");
        return;
    }
    QProcess proc;
    proc.setProgram(pythonBin);
    proc.setArguments({"-m", "jarvis.core.daemon"});
    proc.setWorkingDirectory(m_projectRoot);
    QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
    env.insert("PYTHONPATH", m_projectRoot);
    env.insert("JARVIS_ROOT", m_projectRoot);
    proc.setProcessEnvironment(env);
    const bool ok = proc.startDetached();
    showToast(ok ? "Запускаю Jarvis Core..." : "Не удалось запустить Jarvis Core.");
}

void JarvisBridge::stopDaemon() {
    sendJson({{"cmd", "shutdown_daemon"}});
    showToast("Останавливаю Jarvis Core...");
}

void JarvisBridge::copyToClipboard(const QString &text) {
    if (auto *cb = QGuiApplication::clipboard()) {
        cb->setText(text);
        showToast("Скопировано в буфер обмена.");
    }
}
