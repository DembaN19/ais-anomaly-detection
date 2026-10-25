from pyspark.sql import SparkSession
from pyspark.sql.functions import col, from_json
from pyspark.sql.types import DoubleType, IntegerType, StringType, StructField, StructType

SCHEMA = StructType(
    [
        StructField("mmsi", IntegerType()),
        StructField("latitude", DoubleType()),
        StructField("longitude", DoubleType()),
        StructField("observed_at", StringType()),
    ]
)


def main() -> None:
    spark = SparkSession.builder.appName("ais-streaming").getOrCreate()
    raw = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", "kafka:9092")
        .option("subscribe", "ais.positions.v1")
        .option("startingOffsets", "latest")
        .load()
    )
    events = raw.select(from_json(col("value").cast("string"), SCHEMA).alias("e")).select("e.*")
    query = (
        events.writeStream.format("parquet")
        .outputMode("append")
        .option("path", "/data/silver/ais")
        .option("checkpointLocation", "/data/checkpoints/ais")
        .start()
    )
    query.awaitTermination()


if __name__ == "__main__":
    main()
