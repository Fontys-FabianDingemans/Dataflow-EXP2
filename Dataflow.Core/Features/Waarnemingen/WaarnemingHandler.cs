using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Dataflow.Cache;
using Dataflow.Core.Agents;
using Dataflow.Core.Options;
using Dataflow.ResultStore;
using Dataflow.ResultStore.Waarnemingen;
using Microsoft.Extensions.Logging;

namespace Dataflow.Core.Features.Waarnemingen;

public class WaarnemingHandler(ILogger<WaarnemingHandler> logger, FormattingAgent formatting, ComparisonAgent comparison, WaarnemingResultStore store, RedisCacheService redisCache)
{
    public async Task CollectWaarnemingenAsync(CollectWaarnemingenRequest request, CancellationToken ct)
    {
        MergeResult? cashedData = redisCache.GetCachedData<MergeResult>(CacheKey.ToKey(request));
        if (cashedData is null)
        {
            logger.CollectingWaarnemingen(request.JobId, request);
            var waarnemingen = await formatting.CollectAsync(request.JobId,
                request.MinCoord, request.MaxCoord,
                request.DateFrom, request.DateTo,
                ct
            );

            logger.ComparingWaarnemingen(request.JobId);
            var comparisons = await comparison.CompareAsync(request.JobId, waarnemingen, ct);

            await store.SetAsync(request.JobId, comparisons, ct);
            redisCache.SetCachedData(CacheKey.ToKey(request), cashedData);
            logger.StoredWaarnemingen(request.JobId, comparisons.Waarnemingen.Count);
            await UpdateStatisticsAsync(comparisons.Waarnemingen, ct);
        }
        else
        {
            await store.SetAsync(request.JobId, cashedData, ct);
        }
    }

    private static async Task UpdateStatisticsAsync(IReadOnlyList<Waarneming> waarnemingen, CancellationToken ct)
    {
        var folder = Directory.CreateDirectory(Path.Combine(Path.GetTempPath(), "dataflow-statistics"));
        foreach (var old in folder.GetFiles("*.csv").Where(f => f.CreationTimeUtc < DateTime.UtcNow.AddDays(-30)))
            old.Delete();

        var lines = waarnemingen
            .GroupBy(w => w.Soortgroep ?? "Onbekend")
            .Select(g =>
            {
                var total = g.Sum(w => w.Aantal ?? 1);
                var average = g.Average(w => w.VervagingMeters ?? 0);
                return string.Create(CultureInfo.InvariantCulture, $"{g.Key};{g.Count()};{total};{average:F1}");
            });

        var file = Path.Combine(folder.FullName, $"{DateTime.UtcNow:yyyy-MM-dd-HHmmss}.csv");
        await File.WriteAllLinesAsync(file, lines, ct);
    }
}
