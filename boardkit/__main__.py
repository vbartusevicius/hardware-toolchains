"""board <command>: the shared board tooling, run anywhere inside a hardware project.

board circuits                          netlists, parts lists and the assembly parts list
board schematic <board> ...             .kicad_sch drawings (slow, optional)
board components [<board> ...]          part positions, sizes and heights for the CAD side
board render <board> [<label>]          layer views with DRC markers
board photo [--out <dir>] [<board> ...] raytraced pictures for READMEs
board drawing <board> <out.pdf>         hand-assembly drawing
board jlc check|snapshot|stock          JLCPCB parts: check, refresh the committed reference, live stock
board release [<board> ...]             fabrication release and panel
board orders [<release dir>] [--check]  parts orders for one device
"""

import sys


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    if command == "circuits":
        from boardkit import gen_circuits

        return gen_circuits.main()
    if command == "schematic" and args:
        from boardkit import gen_circuits

        return 0 if all([gen_circuits.draw_schematic(b) for b in args]) else 1
    if command == "components":
        from boardkit import components

        return components.main(args)
    if command == "render" and args:
        from boardkit import render_board

        render_board.render(args[0], args[1] if len(args) > 1 else "routed")
        return 0
    if command == "photo":
        from boardkit import photo

        return photo.main(args)
    if command == "drawing" and len(args) == 2:
        from boardkit import assembly_drawing

        assembly_drawing.write(*args)
        return 0
    if command == "jlc":
        from boardkit import jlc_parts

        return jlc_parts.main(args)
    if command == "release":
        from boardkit import release

        return release.main(args)
    if command == "orders":
        from boardkit import order_parts

        return order_parts.main(args)
    print(__doc__)
    return 0 if command in ("-h", "--help", "help") else 2


if __name__ == "__main__":
    sys.exit(main())
