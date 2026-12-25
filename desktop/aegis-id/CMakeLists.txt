cmake_minimum_required(VERSION 3.16)
project(aegis-id VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 REQUIRED COMPONENTS Quick Network)

qt_add_executable(aegis-id
    src/main.cpp
    src/kdf.cpp
    src/backendservice.cpp
)

qt_add_resources(aegis-id "qml"
    PREFIX "/qml"
    BASE src/qml
    FILES src/qml/Main.qml
)

# Brand icon: generated from branding/theme/plymouth/aegis-mark.png (the
# real Aegis mark) by scripts/build-aegisid-icons.py — never invent one.
qt_add_resources(aegis-id "icons"
    PREFIX "/icons"
    BASE data/icons
    FILES data/icons/aegis-id-128.png
        data/icons/aegis-mark-glyph.png
)

target_link_libraries(aegis-id PRIVATE Qt6::Quick Qt6::Network)

install(TARGETS aegis-id RUNTIME DESTINATION bin)
install(FILES data/aegis-id.desktop DESTINATION share/applications)
install(DIRECTORY data/icons/hicolor DESTINATION share/icons
        FILES_MATCHING PATTERN "*.png")

enable_testing()
add_executable(test_kdf test/test_kdf.cpp src/kdf.cpp)
target_link_libraries(test_kdf PRIVATE Qt6::Network)
add_test(NAME kdf-vectors COMMAND test_kdf)
