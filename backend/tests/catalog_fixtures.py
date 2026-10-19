"""Explicit synthetic provisioning for catalog publications in domain fixtures."""

from datetime import UTC, datetime

from sqlalchemy import inspect, select

from flexvpn import catalog
from flexvpn.models import (
    Product,
    ProductCategory,
    ProductProviderMapping,
    ProductVersion,
    ProviderConnection,
    ProviderGroup,
    ProvisioningProfile,
)


def profile(session):
    connection = session.scalar(select(ProviderConnection).where(ProviderConnection.enabled))
    if connection is None:
        connection = ProviderConnection(
            provider_type="pasarguard",
            name="Synthetic catalog",
            endpoint="https://vpn.example.test",
            secret_ref="secret://synthetic/paid",
        )
        session.add(connection)
        session.flush()
    group = session.scalar(
        select(ProviderGroup).where(
            ProviderGroup.provider_connection_id == connection.id, ProviderGroup.external_id == "9"
        )
    )
    if group is None:
        group = ProviderGroup(
            provider_connection_id=connection.id,
            name="Synthetic catalog",
            external_id="9",
            verified_origin=connection.endpoint,
            verified_at=datetime.now(UTC),
        )
        session.add(group)
        session.flush()
    result = session.scalar(
        select(ProvisioningProfile).where(
            ProvisioningProfile.provider_group_id == group.id, ProvisioningProfile.enabled
        )
    )
    if result is None:
        result = ProvisioningProfile(
            label="Synthetic catalog",
            provider_group_id=group.id,
            provider_connection_id=connection.id,
        )
        session.add(result)
        session.flush()
    return result


def publish_version(session, actor, product_id, data):
    columns = {
        c["name"] for c in inspect(session.connection()).get_columns("product_provider_mappings")
    }
    if "profile_id" not in columns:
        assert session.bind.url.database.startswith("flexvpn_migration_")
        previous = list(
            session.scalars(select(ProductVersion).where(ProductVersion.product_id == product_id))
        )
        for row in previous:
            row.is_current = False
        session.flush()
        version = ProductVersion(
            product_id=product_id,
            version_number=len(previous) + 1,
            is_current=data.availability == "available",
            **data.model_dump(exclude={"profile_id", "activate_product"}),
        )
        session.add(version)
        session.get(Product, product_id).state = "available"
        session.flush()
        return version
    if data.availability == catalog.Availability.AVAILABLE and data.profile_id is None:
        previous = session.scalar(
            select(ProductProviderMapping)
            .join(ProductVersion)
            .where(
                ProductVersion.product_id == product_id,
                ProductVersion.is_current,
                ProductProviderMapping.enabled,
            )
        )
        selected = previous.profile_id if previous is not None else profile(session).id
        data = data.model_copy(update={"profile_id": selected})
    version = catalog.publish_version(session, actor, product_id, data)
    product = session.get(Product, product_id)
    if product.state == "disabled" and version.is_current:
        catalog.set_product_state(session, actor, product_id, catalog.Availability.AVAILABLE)
    return version


def historical_catalog(session, terms):
    """Pre-E.3 history for migration tests; no present-day publication is simulated."""
    category = ProductCategory(name="Historical catalog")
    session.add(category)
    session.flush()
    product = Product(category_id=category.id, name="Historical plan")
    session.add(product)
    session.flush()
    version = ProductVersion(
        product_id=product.id, version_number=1, availability="available", is_current=True, **terms
    )
    session.add(version)
    session.flush()
    return category, product, version
