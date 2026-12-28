cmake_minimum_required(VERSION 3.16)
project(aegis-island VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 REQUIRED COMPONENTS Quick DBus)

qt_add_executable(aegis-island
    src/main.cpp
)

qt_add_resources(aegis-island "qml"
    PREFIX "/qml"
    BASE src/qml
    FILES src/qml/Island.qml
)

# The idle capsule carries the real Aegis mark (white-on-transparent
# glyph — the same asset the identity card renders).
qt_add_resources(aegis-island "icons"
    PREFIX "/icons"
    BASE data/icons
    FILES data/icons/aegis-mark-glyph.png
)

target_link_libraries(aegis-island PRIVATE
    Qt6::Quick Qt6::DBus X11 Xext)

install(TARGETS aegis-island RUNTIME DESTINATION bin)
