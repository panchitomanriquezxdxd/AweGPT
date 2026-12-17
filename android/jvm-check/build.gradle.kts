// Comprobación en JVM (sin Android) de las partes puras: MidiParser, quantize/inferGrid y Planner.
//   cd android/jvm-check
//   gradle run --args="../../pc/ejemplo/awegpt_epic_stems/awegpt_epic_Piano.mid ../../pc/ejemplo/awegpt_epic_stems/awegpt_epic_Vocal_Opp.mid"
// (los stems de ejemplo ya vienen en pc/ejemplo; regenera con:  python pc/awegpt_pc.py --stems --out pc/ejemplo/x.mid --seed 7)
// SIN VERIFICAR: este arnés no pudo compilarse en el entorno donde se escribió (repositorios de Gradle bloqueados).
plugins {
    kotlin("jvm") version "2.0.21"
    application
}
repositories { mavenCentral() }
kotlin { jvmToolchain(17) }
sourceSets {
    main {
        kotlin.srcDir("../app/src/main/kotlin")
        // Excluye todo lo que depende de clases de Android
        kotlin.exclude("**/AweTouchService.kt", "**/Overlay.kt", "**/Controller.kt", "**/Vision.kt", "**/MainActivity.kt")
    }
}
application { mainClass.set("com.awegpt.touch.HarnessKt") }
