using System;
using System.Collections.Generic;
using System.Linq;
using ArchUnitNET.Domain;
using ArchUnitNET.Loader;
using ArchUnitNET.NUnit;
using NUnit.Framework;
using static ArchUnitNET.Fluent.ArchRuleDefinition;
using Assembly = System.Reflection.Assembly;

namespace Dataflow.Architecture.Tests;

/// <summary>
/// De architectuurregels A1 t/m A8 van Dataflow. Deze tests draaien mee in de CI en houden een PR tegen als een regel breekt.
/// </summary>
public class ProjectRulesTests
{
    private const string Core = @"^Dataflow\.Core(\..*)?$";
    private const string Api = @"^Dataflow\.Api(\..*)?$";
    private const string Cache = @"^Dataflow\.Cache(\..*)?$";
    private const string ResultStore = @"^Dataflow\.ResultStore(\..*)?$";
    private const string Generators = @"^Dataflow\.Monitoring\.Generators(\..*)?$";

    private static readonly string[] Projecten =
        ["Dataflow.Api", "Dataflow.Core", "Dataflow.Cache", "Dataflow.ResultStore", "Dataflow.Monitoring.Generators"];

    private static readonly ArchUnitNET.Domain.Architecture Dataflow =
        new ArchLoader().LoadAssemblies([.. Projecten.Select(Assembly.Load)]).Build();

    private static void MagNietAfhangenVan(string van, string naar, string reden) =>
        Types().That().ResideInNamespaceMatching(van)
            .Should().NotDependOnAny(Types().That().ResideInNamespaceMatching(naar))
            .Because(reden)
            .WithoutRequiringPositiveResults()
            .Check(Dataflow);

    [Test]
    public void Alle_projecten_zijn_geladen()
    {
        foreach (var project in Projecten)
            Assert.That(Dataflow.Types.Any(t => HoortBij(t, project)), Is.True, project);
    }

    [Test]
    public void A1_Core_hangt_niet_af_van_Api() =>
        MagNietAfhangenVan(Core, Api, "de kern de webkant niet mag kennen");

    [Test]
    public void A2_Core_hangt_niet_af_van_Generators() =>
        MagNietAfhangenVan(Core, Generators, "testgeneratoren geen deel zijn van de kern");

    [TestCase(Core)]
    [TestCase(Cache)]
    [TestCase(Api)]
    [TestCase(Generators)]
    public void A3_ResultStore_hangt_van_geen_ander_project_af(string ander) =>
        MagNietAfhangenVan(ResultStore, ander, "opslag de onderste laag is");

    // Leest de verwijzingen in de dll: types uit NuGet-pakketten zitten niet in het ArchUnitNET-model zelf.
    [TestCase("Dataflow.Core", "Redis", TestName = "A4_Core_verwijst_niet_naar_Redis_pakket")]
    [TestCase("Dataflow.Core", "Microsoft.AspNetCore", TestName = "A5_Core_hangt_niet_af_van_AspNetCore")]
    public void Project_verwijst_niet_naar_pakket(string project, string verboden)
    {
        var gevonden = Assembly.Load(project).GetReferencedAssemblies().Select(r => r.Name!)
            .Where(n => n.Contains(verboden, StringComparison.OrdinalIgnoreCase));
        Assert.That(gevonden, Is.Empty, $"{project} verwijst naar een verboden pakket");
    }

    [Test]
    public void A6_Controllers_kennen_geen_concrete_exportmodules() =>
        MagNietAfhangenVan(@"^Dataflow\.Api\.Controllers$", @"^Dataflow\.Api\.ExportModules\.Modules$",
            "een controller alleen IExportModule hoort te gebruiken");

    // De hoofdnamespace van een project telt ook mee. Een bekende cirkel staat hier als uitzondering:
    // los hem op en haal hem dan uit deze lijst, anders faalt de test.
    [TestCase("Dataflow.Api")]
    [TestCase("Dataflow.Core")]
    [TestCase("Dataflow.Cache")]
    [TestCase("Dataflow.ResultStore", "Dataflow.ResultStore <-> Dataflow.ResultStore.Waarnemingen")]
    [TestCase("Dataflow.Monitoring.Generators")]
    public void A7_Geen_cycli_tussen_namespaces(string project, params string[] bekend) =>
        Assert.That(Cirkels(project), Is.EquivalentTo(bekend), $"cirkels tussen namespaces in {project}");

    [TestCase(Core)]
    [TestCase(ResultStore)]
    [TestCase(Api)]
    [TestCase(Generators)]
    public void A8_Cache_hangt_van_geen_ander_project_af(string ander) =>
        MagNietAfhangenVan(Cache, ander, "de cache los te gebruiken moet zijn");

    // Sommige types, zoals generieke parameters, hebben geen namespace.
    private static bool HoortBij(IType type, string project) =>
        type.Namespace?.FullName is { } naam && (naam == project || naam.StartsWith(project + ".", StringComparison.Ordinal));

    /// <summary>Alle paren namespaces die elkaar, direct of via andere namespaces, gebruiken.</summary>
    private static List<string> Cirkels(string project)
    {
        var gebruikt = Dataflow.Types.Where(t => HoortBij(t, project))
            .SelectMany(t => t.Dependencies)
            .Where(d => HoortBij(d.Origin, project) && HoortBij(d.Target, project))
            .ToLookup(d => d.Origin.Namespace.FullName, d => d.Target.Namespace.FullName);

        var bereikbaar = gebruikt.ToDictionary(g => g.Key, g => Bereik(g.Key));
        return [.. from van in bereikbaar.Keys
                   from naar in bereikbaar[van]
                   where string.CompareOrdinal(van, naar) < 0 && bereikbaar.TryGetValue(naar, out var terug) && terug.Contains(van)
                   select $"{van} <-> {naar}"];

        HashSet<string> Bereik(string begin)
        {
            HashSet<string> gezien = [];
            var open = new Stack<string>(gebruikt[begin]);
            while (open.TryPop(out var volgende))
                if (gezien.Add(volgende))
                    foreach (var verder in gebruikt[volgende])
                        open.Push(verder);
            return gezien;
        }
    }
}
