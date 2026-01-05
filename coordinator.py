from datetime import timedelta
import logging
from types import FunctionType
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import Client, SessionError

_LOGGER = logging.getLogger(__name__)


class TBankUpdateCoordinator(DataUpdateCoordinator):
    data: dict[str, Any]
    money_lookup: dict[str, dict[str, Any]] = {}
    spending_lookup: dict[str, dict[str, Any]] = {}

    add_entities: FunctionType | None = None

    def __init__(
        self, ha: HomeAssistant, config: ConfigEntry, client: Client, user_prefix: str,
    ):
        super().__init__(
            ha,
            _LOGGER,
            # Name of the data. For logging purposes.
            name="T-Bank money sensor",
            config_entry=config,
            # Polling interval. Will only be polled if there are subscribers.
            update_interval=timedelta(hours=3),
            # Set always_update to `False` if the data returned from the
            # api can be compared via `__eq__` to avoid duplicate updates
            # being dispatched to listeners
            always_update=True,
        )
        _LOGGER.info(f"Initializing coordinator with config: {config}")
        self.client: Client = client
        self.user_prefix: str = user_prefix

    async def _async_update_data(self):
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.
        """
        try:
            prev_money_sensors = set(self.money_lookup.keys())
            prev_spending_sensors = set(self.spending_lookup.keys())
            self.data = await self.hass.async_add_executor_job(self.client.run)
            self.money_lookup = _construct_money_lookup(self.data, self.user_prefix)
            self.spending_lookup = _construct_spending_lookup(self.data, self.user_prefix)
            new_money_sensors = set(self.money_lookup.keys()) - prev_money_sensors
            new_spending_sensors = set(self.spending_lookup.keys()) - prev_spending_sensors
            await self._create_new_sensors(new_money_sensors, new_spending_sensors)
        except SessionError as err:
            raise ConfigEntryAuthFailed from err
        except Exception as err:
            _LOGGER.error("Error", exc_info=err)
            raise UpdateFailed(f"Error communicating with API: {err}") from err

        return self.money_lookup

    async def _create_new_sensors(self, money_ids, spending_ids):
        if not self.add_entities:
            return
        self.add_entities(money_ids, spending_ids)


def _prefix(entity_id: str, user_prefix: str) -> str:
    if user_prefix in {"", "root"}:
        return entity_id
    return f"{user_prefix}_{entity_id}".lower()

def _construct_money_lookup(data: dict, user_prefix: str) -> dict[str, dict[str, Any]]:
    def toSnakeCase(s: str) -> str:
        return ("_").join(s.split())

    def generateTranslation():
        return {
            1072: 97,
            1073: 98,
            1074: 118,
            1075: 103,
            1076: 100,
            1077: 101,
            1105: 101,
            1078: 106,
            1079: 122,
            1080: 105,
            1081: 106,
            1082: 107,
            1083: 108,
            1084: 109,
            1085: 110,
            1086: 111,
            1087: 112,
            1088: 114,
            1089: 115,
            1090: 116,
            1091: 117,
            1092: 102,
            1093: 104,
            1094: 122,
            1095: 99,
            1096: 115,
            1097: 115,
            1098: 95,
            1099: 121,
            1100: 95,
            1101: 101,
            1102: 117,
            1103: 97,
            1040: 65,
            1041: 66,
            1042: 86,
            1043: 71,
            1044: 68,
            1045: 69,
            1025: 69,
            1046: 74,
            1047: 90,
            1048: 73,
            1049: 74,
            1050: 75,
            1051: 76,
            1052: 77,
            1053: 78,
            1054: 79,
            1055: 80,
            1056: 82,
            1057: 83,
            1058: 84,
            1059: 85,
            1060: 70,
            1061: 72,
            1062: 90,
            1063: 67,
            1064: 83,
            1065: 83,
            1066: 95,
            1067: 89,
            1068: 95,
            1069: 69,
            1070: 85,
            1071: 65,
        }

    lookup: dict[str, dict[str, Any]] = {}
    tr = generateTranslation()
    bank_accounts = []
    sum = 0

    for bank_account in data["bank"]:
        account_name = bank_account["name"]
        snaked = toSnakeCase(account_name).translate(tr)
        # logger.info(f"{account_name} -> {snaked}")
        currency = bank_account["money"]["currency"]
        money = bank_account["money"]["amount"]
        acc_type = bank_account["type"]
        is_credit = acc_type == "Credit"
        sum += money if not is_credit and currency == "RUB" else 0
        attribs = {
            "currency": bank_account["money"]["currency"],
            "type": acc_type,
            "unit_of_measurement": "₽" if currency == "RUB" else "$",
            "friendly_name": account_name,
        }
        if is_credit:
            attribs["credit_limit"] = bank_account["money"]["credit_limit"]
            attribs["debt"] = bank_account["money"]["debt"]
        account_entity_id = f"sensor.{_prefix(f'money_bank_{snaked}', user_prefix)}".lower()
        bank_accounts.append(account_entity_id)
        lookup[account_entity_id] = {"state": money, "attributes": attribs}
    sensor_bank_id = f"sensor.{_prefix('money_bank', user_prefix)}"
    # TODO: Think of a truly unique ID here. Somehing like f"{user_prefix}_bank" to allow change of entity_id by the user.
    # This applies to all entities generated by this integration. It also presents a challenge of keeping the tree up-to-date.
    # Maybe listening for entity_id change and then reconstructing the tree is possible?
    lookup[sensor_bank_id] = {
        "state": sum,
        "attributes": {
            "currency": "RUB",
            "unit_of_measurement": "₽",
            # We'll see if this is even needed.
            # "accounts": data["bank"],
            "children": bank_accounts,
            "friendly_name": "Bank",
        },
    }

    sum = 0
    investment_accounts = []
    for investment_account in data["investments"]:
        account_name = investment_account["name"].replace(
            "Брокерский счет", "Brokerage account"
        )
        snaked = toSnakeCase(account_name).translate(tr)
        currency = investment_account["money"]["currency"]
        money = investment_account["money"]["amount"]
        sum += money
        account_sensor_name = f"sensor.{_prefix(f'money_invest_{snaked}', user_prefix)}".lower()
        position_entities = []
        position: dict
        for position in investment_account["money"]["positions"]:
            totalRub = position["money"]["RUB"]["total"]
            ticker_stripped = "".join(c for c in position["ticker"] if c.isalnum())
            position["friendly_name"] = (
                f"{position['display']['name']} ({account_name})"
            )
            position["unit_of_measurement"] = "₽"
            position["currency"] = "RUB"
            position_entity_id = f"{account_sensor_name}_{ticker_stripped}".lower()
            position_entities.append(position_entity_id)
            lookup[position_entity_id] = {"state": totalRub, "attributes": position}

        attribs = {
            "currency": investment_account["money"]["currency"],
            "unit_of_measurement": "₽" if currency == "RUB" else "$",
            "friendly_name": account_name,
            # We'll see if this is even needed.
            # "positions": investment_account["money"]["positions"],
            "children": position_entities,
        }
        investment_accounts.append(account_sensor_name)
        lookup[account_sensor_name] = {"state": money, "attributes": attribs}

    sensor_invest_id = f"sensor.{_prefix('money_invest', user_prefix)}"
    lookup[sensor_invest_id] = {
        "state": sum,
        "attributes": {
            "currency": "RUB",
            "unit_of_measurement": "₽",
            # We'll see if this is even needed.
            # "accounts": data["investments"],
            "children": investment_accounts,
            "friendly_name": "Invested",
        },
    }
    lookup[f"sensor.{_prefix('money_total', user_prefix)}"] = {
        "state": data["totalRub"],
        "attributes": {
            # We'll see if this is even needed.
            # "bank": data["bank"],
            # "investments": data["investments"],
            "unit_of_measurement": "₽",
            "currency": "RUB",
            "friendly_name": "Total money (T-Bank)",
            "children": [sensor_bank_id, sensor_invest_id],
        },
    }
    return lookup

def _construct_spending_lookup(data: dict, user_prefix: str) -> dict[str, dict[str, Any]]:
    spending = data["spending"]
    lookup: dict[str, dict[str, Any]] = {}

    category_entities = []

    for category in spending["categories"]:
        sensor_id = f"money_spending_{category["id"]}"
        full_sensor_id = f"sensor.{_prefix(sensor_id, user_prefix)}"
        lookup[full_sensor_id] = {
            "state": category["money"]["amount"],
            "currency": category["money"]["currency"],
            "friendly_name": category["display"]["name"],
            "last_reset": spending["start"],
            "attributes": {
                "color": f"#{category["display"]["color"]}"
            }
        }
        category_entities.append(full_sensor_id)

    name = ("Total spending" if user_prefix in {"", "root"}
    else f"Total spending ({user_prefix})")
    lookup[f"sensor.{_prefix("money_total_spending", user_prefix)}"] = {
        "state": spending["money"]["value"],
        "currency": spending["money"]["currency"],
        "friendly_name": name,
        "last_reset": spending["start"],
        "attributes": {
            "children": category_entities
        }
    }

    return lookup
