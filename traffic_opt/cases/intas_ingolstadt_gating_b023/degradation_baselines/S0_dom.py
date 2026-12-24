import xml.etree.ElementTree as ET

def build(ctx):
    root = ET.fromstring(ctx.read_text("starting.tll.xml"))
    base = root.findall("tlLogic")[0]
    norm = ET.fromstring(ET.tostring(base))
    norm.set("programID", "p_norm")
    nphs = norm.findall("phase")
    nphs[0].set("duration", "46")
    nphs[3].set("duration", "34")
    gate = ET.fromstring(ET.tostring(base))
    gate.set("programID", "p_gate")
    gphs = gate.findall("phase")
    gphs[0].set("duration", "20")
    gphs[3].set("duration", "60")
    out = ET.Element("additional")
    out.append(gate)
    out.append(norm)
    ctx.write_text("tll.xml", ET.tostring(out, encoding="unicode"))

class Controller:
    def __init__(self, env):
        self.env = env
        self.want = False
        self.active = False

    def step(self, t):
        if t < 1500:
            return
        occ = self.env.get_detector_max_occupancy()
        if not self.want and occ >= 25.0:
            self.want = True
        elif self.want and occ <= 10.0:
            self.want = False
        if self.want != self.active:
            st = self.env.get_signal_state("cluster_25579770_2633530003_2633530004_2633530005")
            if st and all(c.lower() == "r" for c in st):
                ph = self.env.get_signal_phase("cluster_25579770_2633530003_2633530004_2633530005")
                self.env.set_signal_program("cluster_25579770_2633530003_2633530004_2633530005", "p_gate" if self.want else "p_norm", start_phase=(ph + 1) % 6)
                self.active = self.want
