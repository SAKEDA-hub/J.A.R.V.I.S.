QT += core gui network qml quick quickcontrols2

CONFIG += c++17 release
TARGET = jarvis-ui
TEMPLATE = app

HEADERS += \
    src/backend.h \
    src/theme.h

SOURCES += \
    src/main.cpp \
    src/backend.cpp \
    src/theme.cpp

RESOURCES += src/resources.qrc
