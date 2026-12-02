import logging

from obi_one.types import TaskType

from obi_one_scripts.scripts.paths import OUT_DIR
from obi_one_scripts.scripts.utils import RemoteTaskManager

L = logging.getLogger(__name__)

CONFIG_ID = "69e73a53-62f6-41ee-8ace-2c9589985d30"
OUTPUT_DIR = OUT_DIR / "single_neuron_sim/cloud"


domains = {
    "cell_a": {
        "virtual_lab_id": "e6030ed8-a589-4be2-80a6-f975406eb1f6",
        "project_id": "2720f785-a3a2-4472-969d-19a53891c817",
    }
}

if __name__ == "__main__":

    logging.basicConfig(level=logging.DEBUG)

    manager = RemoteTaskManager(
        output_dir=OUTPUT_DIR,
        task_type=TaskType.single_neuron_simulation_execution,
        subdomain="cell_a",
        obi_one_deployment="local",
        launch_system_deployment="staging",
        db_deployment="staging",
    )

    #config = create_config(manager)

    #L.info("Config: %s", config)
    manager.run_task(config_id=CONFIG_ID, check_mode="obi-one")
