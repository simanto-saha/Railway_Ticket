import asyncio
import os
from unittest import TestCase
from unittest.mock import patch

from load_balancer import LoadBalancer, configured_backends, starts_local_workers


class LoadBalancerConfigurationTests(TestCase):
    def test_default_worker_pool_matches_cpu_count_and_stats_show_server(self):
        with patch.dict(os.environ, {}, clear=True), patch(
            "load_balancer.os.cpu_count",
            return_value=4,
        ):
            backends = configured_backends()
            stats = LoadBalancer(backends).stats()
            auto_start = starts_local_workers()

        self.assertEqual(
            [backend.port for backend in backends],
            [8000, 8001, 8002, 8003],
        )
        self.assertTrue(auto_start)
        self.assertEqual(stats["server_count"], 1)
        self.assertEqual(stats["cpu_cores"], 4)
        self.assertEqual(stats["worker_count"], 4)
        self.assertEqual(stats["servers"][0]["worker_count"], 4)

    def test_explicit_backends_are_counted_by_host_and_not_spawned(self):
        with patch.dict(
            os.environ,
            {
                "BALANCER_BACKENDS": (
                    "http://10.0.0.1:8000,http://10.0.0.1:8001,"
                    "http://10.0.0.2:8000"
                )
            },
            clear=True,
        ):
            stats = LoadBalancer(configured_backends()).stats()
            auto_start = starts_local_workers()

        self.assertFalse(auto_start)
        self.assertEqual(stats["server_count"], 2)
        self.assertEqual(stats["worker_count"], 3)

    def test_round_robin_selects_each_healthy_worker(self):
        with patch.dict(
            os.environ,
            {"BALANCER_WORKER_COUNT": "3"},
            clear=True,
        ), patch("load_balancer.os.cpu_count", return_value=3):
            balancer = LoadBalancer(configured_backends())
        for backend in balancer.backends:
            backend.healthy = True

        async def selected_ports():
            return [
                (await balancer.choose_backend()).port
                for _ in range(6)
            ]

        self.assertEqual(
            asyncio.run(selected_ports()),
            [8000, 8001, 8002, 8000, 8001, 8002],
        )
