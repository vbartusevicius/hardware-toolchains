// docker buildx bake            build all images for this computer
// docker buildx bake eda        build one
variable "NAMESPACE" { default = "valentas" }
variable "TAG" { default = "dev" }
variable "VERSION" { default = "dev" }
variable "REVISION" { default = "" }

group "default" { targets = ["eda", "cad", "firmware"] }

target "_image" {
  context = "."
  labels = {
    "org.opencontainers.image.source" = "https://github.com/vbartusevicius/hardware-toolchains"
    "org.opencontainers.image.licenses" = "MIT"
    "org.opencontainers.image.version"  = VERSION
    "org.opencontainers.image.revision" = REVISION
  }
}

target "eda" {
  inherits = ["_image"]
  target   = "eda"
  tags     = ["${NAMESPACE}/hardware-eda:${TAG}"]
  labels   = { "org.opencontainers.image.description" = "KiCad, SKiDL, ngspice, KiCadRoutingTools and fastroute for scripted PCB design" }
}

target "cad" {
  inherits = ["_image"]
  target   = "cad"
  tags     = ["${NAMESPACE}/hardware-cad:${TAG}"]
  labels   = { "org.opencontainers.image.description" = "CadQuery, VTK and trimesh for scripted enclosures" }
}

target "firmware" {
  inherits = ["_image"]
  target   = "firmware"
  tags     = ["${NAMESPACE}/hardware-firmware:${TAG}"]
  labels   = { "org.opencontainers.image.description" = "PlatformIO, sanitizers, clang-format and clang-tidy" }
}
