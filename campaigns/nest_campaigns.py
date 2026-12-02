"""NEST simulation campaigns for ``run_campaigns_via_ui.py --specs nest_campaigns``.

Every campaign is built from the same blocks the UI offers for ``NestCircuitSimulationScanConfig``
and serialized to the JSON the UI posts. Population names are read from the staged circuit.
"""

from pathlib import Path

import libsonata

from scripts.obi_launch import CampaignSpec
from obi_one.core.info import Info
from obi_one.core.tuple import NamedTuple
from obi_one.scientific.blocks.neuron_sets.id import PointPopulationIDNeuronSet
from obi_one.scientific.blocks.neuron_sets.population import (
    PointPopulationNeuronSet,
    VirtualPopulationNeuronSet,
)
from obi_one.scientific.blocks.neuron_sets.predefined import PointPopulationPredefinedNeuronSet
from obi_one.scientific.blocks.neuron_sets.property import PointPopulationPropertyNeuronSet
from obi_one.scientific.blocks.neuron_sets.specific import AllPopulationNeurons
from obi_one.scientific.blocks.recordings.soma import (
    SomaVoltageRecording,
    TimeWindowSomaVoltageRecording,
)
from obi_one.scientific.blocks.stimuli.spike.fully_synchronous import FullySynchronousSpikeStimulus
from obi_one.scientific.blocks.stimuli.spike.poisson import PoissonSpikeStimulus
from obi_one.scientific.blocks.stimuli.spike.sinusoidal_poisson import (
    SinusoidalPoissonSpikeStimulus,
)
from obi_one.scientific.blocks.stimuli.stimulus import (
    ConstantCurrentClampSomaticStimulus,
    LinearCurrentClampSomaticStimulus,
    MultiPulseCurrentClampSomaticStimulus,
    SimulationDtSinusoidalCurrentClampSomaticStimulus,
)
from obi_one.scientific.blocks.synaptic_manipulations.connect_disconnect import (
    ConnectSynapticManipulation,
    DisconnectSynapticManipulation,
    ScaleWeightSynapticManipulation,
)
from obi_one.scientific.blocks.synaptic_manipulations.deprecated import (
    ScaleAcetylcholineUSESynapticManipulation,
)
from obi_one.scientific.blocks.timestamps.regular import RegularTimestamps
from obi_one.scientific.blocks.timestamps.single import SingleTimestamp
from obi_one.scientific.from_id.circuit_from_id import CircuitFromID
from obi_one.scientific.tasks.generate_simulations.config.nest.nest_circuit import (
    NestCircuitSimulationScanConfig as Config,
)


def Spec(config: Config, description: str, *, expect_refusal: bool = False) -> CampaignSpec:  # noqa: N802
    """A NEST campaign: its simulations are launched as circuit_simulation, which the service
    must dispatch to the NEST machine task."""
    return CampaignSpec(
        config=config,
        description=description,
        expect_refusal=expect_refusal,
        task_type="circuit_simulation",
        expected_task_type="circuit_simulation_nest_machine",
    )


def _populations(staged: Path) -> tuple[str, int, list[str]]:
    circuit = libsonata.CircuitConfig.from_file(str(staged))
    point = [
        n for n in circuit.node_populations if circuit.node_population_properties(n).type == "nest_point"
    ]
    virtual = sorted(
        n for n in circuit.node_populations if circuit.node_population_properties(n).type == "virtual"
    )
    return point[0], circuit.node_population(point[0]).size, virtual


def _config(circuit_id: str, name: str, length, *, v_init=-80.0) -> Config:
    config = Config.empty_config()
    config.set(Info(campaign_name=f"NEST branch test: {name}", campaign_description=name), name="info")
    config.set(
        Config.Initialize(
            circuit=CircuitFromID(id_str=circuit_id), simulation_length=length, v_init=v_init
        ),
        name="initialize",
    )
    return config


def build(circuit_id: str, staged: Path) -> dict[str, CampaignSpec]:  # noqa: PLR0915
    if staged is None:
        msg = "nest_campaigns needs --staged-circuit (population names are read from it)."
        raise ValueError(msg)
    point, size, virtual = _populations(staged)
    projection = "VPM" if "VPM" in virtual else virtual[0]
    other_projection = "POm" if "POm" in virtual else virtual[-1]
    specs: dict[str, Spec] = {}

    # 1. Step amplitude sweep, no synaptic input: compare against the AdEx steady state.
    c = _config(circuit_id, "step_sweep", 1000.0)
    probe = PointPopulationIDNeuronSet(
        population=point, neuron_ids=NamedTuple(name="probe", elements=[0])
    )
    c.add(probe, name="Probe")
    c.add(
        ConstantCurrentClampSomaticStimulus(
            neuron_set=probe.ref,
            timestamp_offset=200.0,
            duration=500.0,
            amplitude=[-0.1, 0.05, 0.1, 0.2, 0.3, 0.6],
        ),
        name="Step",
    )
    c.add(SomaVoltageRecording(dt=0.1), name="AllV")  # untargeted -> all point neurons
    c.add(SomaVoltageRecording(neuron_set=probe.ref, dt=0.025), name="ProbeVdt")
    specs["step_sweep"] = Spec(c.validated_config(), "constant clamp amplitude sweep x6")

    # 2. Every clamp waveform on the same neuron, separated in time, x two initial voltages.
    c = _config(circuit_id, "protocols", 1500.0, v_init=[-80.0, -60.0])
    c.add(probe, name="Probe")
    c.add(
        LinearCurrentClampSomaticStimulus(
            neuron_set=probe.ref,
            timestamp_offset=100.0,
            duration=300.0,
            amplitude_start=0.0,
            amplitude_end=0.4,
        ),
        name="Ramp",
    )
    c.add(
        MultiPulseCurrentClampSomaticStimulus(
            neuron_set=probe.ref,
            timestamp_offset=500.0,
            duration=200.0,
            amplitude=0.8,
            width=5.0,
            frequency=20.0,
        ),
        name="Pulses",
    )
    c.add(
        SimulationDtSinusoidalCurrentClampSomaticStimulus(
            neuron_set=probe.ref,
            timestamp_offset=750.0,
            duration=200.0,
            maximum_amplitude=0.15,
            frequency=10.0,
        ),
        name="Sine",
    )
    reps = RegularTimestamps(start_time=1000.0, interval=100.0, number_of_repetitions=4)
    c.add(reps, name="Every100ms")
    c.add(
        ConstantCurrentClampSomaticStimulus(
            neuron_set=probe.ref, timestamps=reps.ref, duration=20.0, amplitude=0.5
        ),
        name="RepeatedStep",
    )
    c.add(SomaVoltageRecording(neuron_set=probe.ref, dt=0.1), name="ProbeV")
    c.add(
        TimeWindowSomaVoltageRecording(neuron_set=probe.ref, dt=0.05, start_time=495.0, end_time=560.0),
        name="PulsesZoom",
    )
    c.add(
        TimeWindowSomaVoltageRecording(dt=0.025, start_time=0.0, end_time=20.0),
        name="InitialTransient",
    )
    specs["protocols"] = Spec(c.validated_config(), "ramp, pulses, sine, repeated step x v_init 2")

    # 3. Synaptic drive: default-source Poisson replay, a volley, disconnect/reconnect, scaling.
    c = _config(circuit_id, "synaptic", 1000.0)
    c.add(probe, name="Probe")
    vpm = VirtualPopulationNeuronSet(population=projection)
    c.add(vpm, name="Projection")
    pom = VirtualPopulationNeuronSet(population=other_projection)
    c.add(pom, name="OtherProjection")
    cut = SingleTimestamp(start_time=300.0)
    c.add(cut, name="Cut")
    restore = SingleTimestamp(start_time=600.0)
    c.add(restore, name="Restore")
    c.add(PoissonSpikeStimulus(frequency=[2.0, 5.0], duration=1000.0), name="Background")
    c.add(
        FullySynchronousSpikeStimulus(source_neuron_set=vpm.ref, timestamp_offset=850.0),
        name="Volley",
    )
    c.add(
        DisconnectSynapticManipulation(timestamps=cut.ref),  # untargeted presynaptic
        name="CutAll",
    )
    c.add(ConnectSynapticManipulation(timestamps=restore.ref), name="RestoreAll")
    c.add(
        ScaleWeightSynapticManipulation(presynaptic_neuron_set=pom.ref, weight_scaling=0.5),
        name="WeakerPOm",
    )
    c.add(SomaVoltageRecording(dt=0.1), name="AllV")
    c.add(
        TimeWindowSomaVoltageRecording(neuron_set=probe.ref, dt=0.025, start_time=845.0, end_time=880.0),
        name="VolleyZoom",
    )
    specs["synaptic"] = Spec(c.validated_config(), "Poisson x2 rates + volley + cut/restore")

    # 4. Other spike sources + predefined/property/population neuron sets, longer run.
    c = _config(circuit_id, "spike_sources", 2000.0)
    pop_set = PointPopulationNeuronSet(population=point)
    c.add(pop_set, name="PointPopulation")
    prop_set = PointPopulationPropertyNeuronSet(
        population=point, property_filter={"filter_dict": {"model_template": ["aeif_cond_alpha"]}}
    )
    c.add(prop_set, name="ByTemplate")
    c.add(
        SinusoidalPoissonSpikeStimulus(
            source_neuron_set=vpm.ref,
            targeted_neuron_set=pop_set.ref,
            duration=2000.0,
            minimum_rate=0.5,
            maximum_rate=20.0,
            modulation_frequency_hz=2.0,
        ),
        name="ThetaVPM",
    )
    c.add(vpm, name="Projection")
    c.add(
        ConstantCurrentClampSomaticStimulus(
            neuron_set=prop_set.ref, timestamp_offset=1000.0, duration=500.0, amplitude=-0.05
        ),
        name="Hyperpol",
    )
    c.add(SomaVoltageRecording(neuron_set=prop_set.ref, dt=0.5), name="PropV")
    specs["spike_sources"] = Spec(c.validated_config(), "sinusoidal Poisson + property/pop sets")

    # 5. Many coordinates in one campaign (grid of amplitude x duration).
    c = _config(circuit_id, "grid", 400.0)
    c.add(probe, name="Probe")
    c.add(
        ConstantCurrentClampSomaticStimulus(
            neuron_set=probe.ref,
            timestamp_offset=50.0,
            duration=[100.0, 250.0],
            amplitude=[0.25, 0.4],
        ),
        name="Step",
    )
    c.add(SomaVoltageRecording(neuron_set=probe.ref, dt=0.25), name="ProbeV")
    specs["grid"] = Spec(c.validated_config(), "2x2 grid of amplitude x duration")

    # Predefined node set inherited from the NEURON circuit, defined by an attribute the point
    # population does not have; and one that resolves.
    for node_set, label in (("Excitatory", "predefined_missing_attr"), ("hex0", "predefined_ok")):
        c = _config(circuit_id, label, 200.0)
        predefined = PointPopulationPredefinedNeuronSet(population=point, node_set=node_set)
        c.add(predefined, name="Predefined")
        c.add(
            ConstantCurrentClampSomaticStimulus(
                neuron_set=predefined.ref, timestamp_offset=50.0, duration=100.0, amplitude=0.1
            ),
            name="Step",
        )
        c.add(SomaVoltageRecording(neuron_set=predefined.ref, dt=0.1), name="V")
        # obi-one refuses a neuron set that resolves to no neuron (Excitatory filters on an
        # attribute the simplified circuit lacks); hex0 resolves.
        specs[label] = Spec(
            c.validated_config(),
            f"PointPopulationPredefinedNeuronSet {node_set}",
            expect_refusal=label == "predefined_missing_attr",
        )

    # Multi-neuron circuits: different clamps on disjoint subsets, recurrence on / cut from 0 ms.
    if size >= 8:
        for label, cut_recurrence in (("multi_target", False), ("multi_target_cut", True)):
            c = _config(circuit_id, label, 1000.0)
            groups = {
                "StepPair": [0, 1],
                "RampPair": [2, 3],
                "PulseCell": [4],
                "SineCell": [5],
            }
            sets = {}
            for name, ids in groups.items():
                sets[name] = PointPopulationIDNeuronSet(
                    population=point, neuron_ids=NamedTuple(name=name, elements=ids)
                )
                c.add(sets[name], name=name)
            c.add(
                ConstantCurrentClampSomaticStimulus(
                    neuron_set=sets["StepPair"].ref,
                    timestamp_offset=100.0,
                    duration=800.0,
                    amplitude=0.6,
                ),
                name="Step",
            )
            c.add(
                LinearCurrentClampSomaticStimulus(
                    neuron_set=sets["RampPair"].ref,
                    timestamp_offset=100.0,
                    duration=800.0,
                    amplitude_start=0.0,
                    amplitude_end=0.8,
                ),
                name="Ramp",
            )
            c.add(
                MultiPulseCurrentClampSomaticStimulus(
                    neuron_set=sets["PulseCell"].ref,
                    timestamp_offset=100.0,
                    duration=800.0,
                    amplitude=1.0,
                    width=3.0,
                    frequency=40.0,
                ),
                name="Pulses",
            )
            c.add(
                SimulationDtSinusoidalCurrentClampSomaticStimulus(
                    neuron_set=sets["SineCell"].ref,
                    timestamp_offset=100.0,
                    duration=800.0,
                    maximum_amplitude=0.5,
                    frequency=5.0,
                ),
                name="Sine",
            )
            if cut_recurrence:
                c.add(DisconnectSynapticManipulation(), name="CutRecurrence")
            c.add(SomaVoltageRecording(dt=0.1), name="AllV")
            specs[label] = Spec(c.validated_config(), f"disjoint clamps, recurrence cut={cut_recurrence}")

    # Round 2 (after review): untargeted Scale weight now covers the projections.
    c = _config(circuit_id, "scale_untargeted", 600.0)
    c.add(probe, name="Probe")
    c.add(PoissonSpikeStimulus(frequency=5.0, duration=600.0), name="Background")
    c.add(ScaleWeightSynapticManipulation(weight_scaling=[0.0, 1.0, 2.0]), name="ScaleAll")
    c.add(SomaVoltageRecording(dt=0.1), name="AllV")
    specs["scale_untargeted"] = Spec(c.validated_config(), "untargeted ScaleWeight x {0,1,2}")

    # Explicit "All populations (all types)" as a disconnect source, timed.
    c = _config(circuit_id, "all_population_source", 600.0)
    everyone = AllPopulationNeurons()
    c.add(everyone, name="Everyone")
    c.add(PoissonSpikeStimulus(frequency=5.0, duration=600.0), name="Background")
    at = SingleTimestamp(start_time=200.0)
    c.add(at, name="At200")
    c.add(
        DisconnectSynapticManipulation(presynaptic_neuron_set=everyone.ref, timestamps=at.ref),
        name="CutEveryone",
    )
    c.add(SomaVoltageRecording(dt=0.1), name="AllV")
    specs["all_population_source"] = Spec(c.validated_config(), "AllPopulationNeurons source")

    if size >= 8:
        # Replay from the simulated population itself, through the recurrent edges.
        c = _config(circuit_id, "replay_from_point", 500.0)
        pts = PointPopulationNeuronSet(population=point)
        c.add(pts, name="PointPop")
        c.add(
            FullySynchronousSpikeStimulus(source_neuron_set=pts.ref, timestamp_offset=200.0),
            name="PointVolley",
        )
        c.add(SomaVoltageRecording(dt=0.025), name="AllV")
        specs["replay_from_point"] = Spec(c.validated_config(), "volley replayed from point pop")

    # Empty / unresolvable neuron sets in every role.
    for role in ("recording", "spike_target", "manipulation_source", "spike_source"):
        c = _config(circuit_id, f"refuse_empty_{role}", 300.0)
        exc = PointPopulationPredefinedNeuronSet(population=point, node_set="Excitatory")
        c.add(exc, name="Exc")
        if role == "recording":
            c.add(SomaVoltageRecording(neuron_set=exc.ref, dt=0.1), name="V")
        elif role == "spike_target":
            c.add(PoissonSpikeStimulus(targeted_neuron_set=exc.ref, duration=300.0), name="P")
        elif role == "manipulation_source":
            c.add(DisconnectSynapticManipulation(postsynaptic_neuron_set=exc.ref), name="Cut")
        else:
            from obi_one.scientific.blocks.neuron_sets.predefined import (
                VirtualPopulationPredefinedNeuronSet,
            )
            vexc = VirtualPopulationPredefinedNeuronSet(population=projection, node_set="Excitatory")
            c.add(vexc, name="VExc")
            c.add(PoissonSpikeStimulus(source_neuron_set=vexc.ref, duration=300.0), name="P")
        specs[f"refuse_empty_{role}"] = Spec(
            c.validated_config(), f"Excitatory predefined set as {role}", expect_refusal=True
        )

    # Refusals ---------------------------------------------------------------------------------
    def refusal(label, description, add):
        c = _config(circuit_id, label, 500.0)
        c.add(probe, name="Probe")
        add(c)
        specs[label] = Spec(c.validated_config(), description, expect_refusal=True)

    refusal(
        "refuse_recording_dt",
        "recording Timestep 0.03 ms not a multiple of 0.025",
        lambda c: c.add(SomaVoltageRecording(dt=0.03), name="TooFine"),
    )
    refusal(
        "refuse_pulse_width",
        "pulse width 60 ms > period 50 ms",
        lambda c: c.add(
            MultiPulseCurrentClampSomaticStimulus(
                neuron_set=probe.ref, duration=200.0, amplitude=0.5, width=60.0, frequency=20.0
            ),
            name="Pulses",
        ),
    )
    refusal(
        "refuse_ach_manipulation",
        "ScaleAcetylcholineUSE manipulation (offered in the UI dropdown)",
        lambda c: c.add(ScaleAcetylcholineUSESynapticManipulation(), name="ACh"),
    )

    def off_step(c):
        t = SingleTimestamp(start_time=100.01)
        c.add(t, name="OffStep")
        c.add(DisconnectSynapticManipulation(timestamps=t.ref), name="Cut")

    refusal("refuse_manipulation_off_step", "manipulation at 100.01 ms", off_step)
    refusal(
        "refuse_sine_nyquist",
        "sinusoid at 20 kHz >= Nyquist at 0.025 ms",
        lambda c: c.add(
            SimulationDtSinusoidalCurrentClampSomaticStimulus(
                neuron_set=probe.ref, duration=100.0, maximum_amplitude=0.1, frequency=20000.0
            ),
            name="Sine",
        ),
    )

    def memory(c):
        c.initialize.simulation_length = 12000.0
        for i in range(int(4e7 / (size * 12000 / 0.025)) + 1):
            c.add(SomaVoltageRecording(dt=0.025), name=f"V{i}")

    refusal("refuse_memory", "recordings over MAX_NEST_RECORDED_SAMPLES", memory)
    return specs
