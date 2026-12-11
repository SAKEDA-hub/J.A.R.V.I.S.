import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

ScrollView {
    id: root
    clip: true
    contentWidth: availableWidth

    function cfgGet(section, key, fallback) {
        if (!jarvis.config || !jarvis.config[section]) return fallback
        const v = jarvis.config[section][key]
        return (v !== undefined && v !== null) ? v : fallback
    }

    function saveAiAndVoice() {
        jarvis.saveConfigPatch({
            router: {
                tier1_provider: t1Prov.currentText,
                tier1_model: t1Model.text.trim(),
                tier2_provider: t2Prov.currentText,
                tier2_model: t2Model.text.trim(),
                opencode_workspace: opencodeWorkspace.text.trim(),
                auto_escalate_coding: autoEscalate.checked
            },
            stt: {
                provider: sttProv.currentText,
                whisper_model: whisperSize.currentText,
                language: sttLang.currentText
            },
            tts: {
                provider: ttsProv.currentText,
                gemini_voice: geminiVoice.currentText,
                voice_enhance: voiceEnhanceToggle.checked,
                edge_voice_ru: edgeRu.text.trim(),
                edge_voice_en: edgeEn.text.trim(),
                rate: ttsRate.text.trim(),
                pitch: ttsPitch.text.trim(),
                voice_sample_path: samplePath.text.trim()
            },
            voice: {
                input_device: micSelect.currentText,
                vad_silence_seconds: Number(vadSilence.value.toFixed(1))
            },
            messengers: {
                announce_incoming: announceMsgToggle.checked
            }
        })
    }

    function saveKeys() {
        const upd = {}
        if (kGemini.text.trim()) upd["GEMINI_API_KEY"] = kGemini.text.trim()
        if (kElevenKey.text.trim()) upd["ELEVENLABS_API_KEY"] = kElevenKey.text.trim()
        if (kElevenVoice.text.trim()) upd["ELEVENLABS_VOICE_ID"] = kElevenVoice.text.trim()
        if (kOpenAi.text.trim()) upd["OPENAI_API_KEY"] = kOpenAi.text.trim()
        if (kAnthropic.text.trim()) upd["ANTHROPIC_API_KEY"] = kAnthropic.text.trim()
        if (kDeepseek.text.trim()) upd["DEEPSEEK_API_KEY"] = kDeepseek.text.trim()
        if (kGroq.text.trim()) upd["GROQ_API_KEY"] = kGroq.text.trim()
        if (kOllama.text.trim()) upd["OLLAMA_BASE_URL"] = kOllama.text.trim()
        jarvis.saveSecrets(upd)
        kGemini.text = ""; kElevenKey.text = ""; kElevenVoice.text = ""
        kOpenAi.text = ""; kAnthropic.text = ""; kDeepseek.text = ""; kGroq.text = ""
    }

    ColumnLayout {
        width: root.availableWidth
        spacing: 16

        Column {
            spacing: 4
            Text {
                text: "ИИ-мозг, API-ключи и Голос"
                color: theme.textPrimary
                font.pixelSize: 22
                font.bold: true
            }
            Text {
                text: "Настрой 3-уровневый роутер моделей, распознавание речи (STT) и голос Джарвиса (TTS). Ключи хранятся локально в .env (chmod 600)."
                color: theme.textSecondary
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                width: root.availableWidth - 20
            }
        }

        // AI Router Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: aiCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: aiCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "МАРШРУТИЗАТОР МОДЕЛЕЙ (УРОВЕНЬ 1 / УРОВЕНЬ 2)"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 12
                    rowSpacing: 8

                    ComboBox {
                        id: t1Prov
                        Layout.fillWidth: true
                        model: ["opencode_cli", "gemini", "openai", "deepseek", "openrouter", "groq", "ollama", "offline"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("router", "tier1_provider", "opencode_cli")))
                    }
                    TextField {
                        id: t1Model
                        Layout.fillWidth: true
                        placeholderText: "Модель Уровня 1 (provider/model, необязательно)"
                        text: root.cfgGet("router", "tier1_model", "")
                        color: theme.textPrimary
                    }

                    ComboBox {
                        id: t2Prov
                        Layout.fillWidth: true
                        model: ["claude_cli", "codex_cli", "opencode_cli", "gemini", "anthropic", "deepseek", "openai"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("router", "tier2_provider", "opencode_cli")))
                    }
                    TextField {
                        id: t2Model
                        Layout.fillWidth: true
                        placeholderText: "Модель Уровня 2 (если выбран API)"
                        text: root.cfgGet("router", "tier2_model", "gemini-3.8-flash")
                        color: theme.textPrimary
                    }

                    TextField {
                        id: opencodeWorkspace
                        Layout.fillWidth: true
                        Layout.columnSpan: 2
                        placeholderText: "Папка проекта для OpenCode (например ~/Work/my-project)"
                        text: root.cfgGet("router", "opencode_workspace", "")
                        color: theme.textPrimary
                    }
                }

                CheckBox {
                    id: autoEscalate
                    text: "Автоматически отправлять задачи на создание проектов и кодинг в фон (Уровень 2)"
                    checked: root.cfgGet("router", "auto_escalate_coding", true)
                    Material.accent: theme.accent
                }
            }
        }

        // Voice STT + TTS Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: voiceCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: voiceCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "ГОЛОСОВОЙ КОНВЕЙЕР (PIPEWIRE • STT • TTS)"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 3
                    columnSpacing: 10
                    rowSpacing: 8

                    ComboBox {
                        id: sttProv
                        Layout.fillWidth: true
                        model: ["auto", "faster_whisper", "gemini", "openai_whisper"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("stt", "provider", "auto")))
                    }
                    ComboBox {
                        id: whisperSize
                        Layout.fillWidth: true
                        model: ["tiny", "base", "small", "medium"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("stt", "whisper_model", "tiny")))
                    }
                    ComboBox {
                        id: sttLang
                        Layout.fillWidth: true
                        model: ["ru", "en", "auto"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("stt", "language", "ru")))
                    }

                    ComboBox {
                        id: ttsProv
                        Layout.fillWidth: true
                        model: ["edge_tts", "piper", "gemini_tts", "elevenlabs", "local_clone"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("tts", "provider", "edge_tts")))
                    }
                    ComboBox {
                        id: geminiVoice
                        Layout.fillWidth: true
                        model: ["Charon", "Orus", "Fenrir", "Alnilam", "Rasalgethi", "Puck"]
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("tts", "gemini_voice", "Charon")))
                    }
                    CheckBox {
                        id: voiceEnhanceToggle
                        text: "Студийный эквалайзер"
                        checked: root.cfgGet("tts", "voice_enhance", false)
                        Material.accent: theme.accent
                    }
                    TextField {
                        id: edgeRu
                        Layout.fillWidth: true
                        placeholderText: "Edge-TTS RU голос"
                        text: root.cfgGet("tts", "edge_voice_ru", "ru-RU-DmitryNeural")
                        color: theme.textPrimary
                    }
                    TextField {
                        id: edgeEn
                        Layout.fillWidth: true
                        placeholderText: "Edge-TTS EN голос"
                        text: root.cfgGet("tts", "edge_voice_en", "en-GB-RyanNeural")
                        color: theme.textPrimary
                    }
                    TextField {
                        id: ttsRate
                        Layout.fillWidth: true
                        placeholderText: "Скорость (+0%)"
                        text: root.cfgGet("tts", "rate", "+0%")
                        color: theme.textPrimary
                    }
                    TextField {
                        id: ttsPitch
                        Layout.fillWidth: true
                        placeholderText: "Тон (+0Hz)"
                        text: root.cfgGet("tts", "pitch", "+0Hz")
                        color: theme.textPrimary
                    }
                    TextField {
                        id: samplePath
                        Layout.columnSpan: 2
                        Layout.fillWidth: true
                        placeholderText: "Сэмпл голоса (voice_samples/jarvis.wav)"
                        text: root.cfgGet("tts", "voice_sample_path", "voice_samples/jarvis.wav")
                        color: theme.textPrimary
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Text {
                        text: "Микрофон:"
                        color: theme.textSecondary
                        font.pixelSize: 12
                    }
                    ComboBox {
                        id: micSelect
                        Layout.fillWidth: true
                        model: (jarvis.audioDevices || []).map(d => d.name)
                        currentIndex: Math.max(0, model.indexOf(root.cfgGet("voice", "input_device", "default")))
                    }
                    Text {
                        text: "Пауза VAD: " + vadSilence.value.toFixed(1) + " с"
                        color: theme.textSecondary
                        font.pixelSize: 12
                    }
                    Slider {
                        id: vadSilence
                        from: 0.6; to: 3.0; stepSize: 0.1
                        value: root.cfgGet("voice", "vad_silence_seconds", 0.6)
                        Material.accent: theme.accent
                    }
                }

                CheckBox {
                    id: announceMsgToggle
                    text: "Автоматически озвучивать новые входящие сообщения из мессенджеров (Telegram, Discord, WhatsApp, VK)"
                    checked: root.cfgGet("messengers", "announce_incoming", true)
                    Material.accent: theme.accent
                }

                RowLayout {
                    spacing: 10
                    Button {
                        text: "Сохранить настройки ИИ и голоса"
                        highlighted: true
                        Material.background: theme.accent
                        Material.foreground: theme.accentForeground
                        Material.roundedScale: Math.min(8, theme.radius)
                        onClicked: root.saveAiAndVoice()
                    }
                    Button {
                        text: "▶ Тест голоса Джарвиса"
                        Material.background: theme.bgCardAlt
                        Material.foreground: theme.accent
                        Material.roundedScale: Math.min(8, theme.radius)
                        onClicked: jarvis.testVoice("")
                    }
                }
            }
        }

        // API Keys (.env) Card
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: keysCol.implicitHeight + 28
            color: theme.bgCard
            radius: theme.radius
            border.color: theme.border
            border.width: 1

            ColumnLayout {
                id: keysCol
                anchors.fill: parent
                anchors.margins: 16
                spacing: 10

                Text {
                    text: "API-КЛЮЧИ (ХРАНЯТСЯ ЛОКАЛЬНО В .env, НЕ ПОПАДАЮТ В GIT)"
                    color: theme.textSecondary
                    font.pixelSize: 11
                    font.bold: true
                    font.letterSpacing: 1.4
                }

                function badge(secretsObj, k) {
                    const info = secretsObj ? secretsObj[k] : null
                    return (info && info.configured) ? ("Настроен " + info.preview) : "Не задан"
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 12
                    rowSpacing: 8

                    TextField { id: kGemini; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "GEMINI_API_KEY (" + keysCol.badge(jarvis.secrets, "GEMINI_API_KEY") + ")"; color: theme.textPrimary }
                    TextField { id: kElevenKey; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "ELEVENLABS_API_KEY (" + keysCol.badge(jarvis.secrets, "ELEVENLABS_API_KEY") + ")"; color: theme.textPrimary }
                    TextField { id: kElevenVoice; Layout.fillWidth: true; placeholderText: "ELEVENLABS_VOICE_ID (" + keysCol.badge(jarvis.secrets, "ELEVENLABS_VOICE_ID") + ")"; color: theme.textPrimary }
                    TextField { id: kOpenAi; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "OPENAI_API_KEY (" + keysCol.badge(jarvis.secrets, "OPENAI_API_KEY") + ")"; color: theme.textPrimary }
                    TextField { id: kAnthropic; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "ANTHROPIC_API_KEY (" + keysCol.badge(jarvis.secrets, "ANTHROPIC_API_KEY") + ")"; color: theme.textPrimary }
                    TextField { id: kDeepseek; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "DEEPSEEK_API_KEY (" + keysCol.badge(jarvis.secrets, "DEEPSEEK_API_KEY") + ")"; color: theme.textPrimary }
                    TextField { id: kGroq; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "GROQ_API_KEY (" + keysCol.badge(jarvis.secrets, "GROQ_API_KEY") + ")"; color: theme.textPrimary }
                    TextField { id: kOllama; Layout.fillWidth: true; placeholderText: "OLLAMA_BASE_URL (" + keysCol.badge(jarvis.secrets, "OLLAMA_BASE_URL") + ")"; color: theme.textPrimary }
                }

                Button {
                    text: "Сохранить ключи в локальный .env"
                    highlighted: true
                    Material.background: theme.accent
                    Material.foreground: theme.accentForeground
                    Material.roundedScale: Math.min(8, theme.radius)
                    onClicked: root.saveKeys()
                }
            }
        }
    }
}
